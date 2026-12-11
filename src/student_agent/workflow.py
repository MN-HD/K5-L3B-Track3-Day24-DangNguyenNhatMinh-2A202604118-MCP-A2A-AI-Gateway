"""Coordinate a case investigation through the MCP evidence gateway."""

from datetime import datetime
from decimal import Decimal

from .fallback import insufficient_evidence_output
from .payments import payment_issue


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def ids(rows, field):
    return list(dict.fromkeys(row[field] for row in rows if row.get(field)))


class Investigation:
    def __init__(self, case, gateway, trace):
        self.case = case
        self.cid = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.refs = []
        self.result = insufficient_evidence_output(self.cid, reason="EVIDENCE_INCOMPLETE")
        self.entities = self.result["affected_entities"]

    def event(self, kind, actor, **fields):
        self.trace.emit(case_id=self.cid, event_type=kind, actor=actor, **fields)

    async def read(self, agent, tool, **args):
        self.event("task_assigned", "coordinator", target=agent, decision_code=tool.upper())
        response = await self.gateway.call(tool, case_id=self.cid, **args)
        ref = response["evidence_ref"]
        if ref not in self.refs:
            self.refs.append(ref)
        self.event("tool_result_consumed", agent, tool_name=tool, evidence_refs=[ref])
        self.event("handoff", agent, target="coordinator", evidence_refs=[ref])
        return response["data"]

    async def policy(self, topic):
        return await self.read("policy-agent", "get_policy", topic=topic)

    def decide(self, issue, status, action, party, *, party_id=None, lines=()):
        self.result["assessment"] = {
            "primary_issue": issue,
            "case_status": status,
            "confidence": 0.95,
        }
        self.result["root_cause_analysis"] = {
            "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
            "responsible_parties": [{"party_type": party, "party_id": party_id}],
        }
        self.result["resolution_actions"] = [action]
        amounts = [
            {"reason_code": issue.upper(), "amount_brl": float(money(value)), "entity_id": entity}
            for entity, value in lines
            if value > 0
        ]
        self.result["financial_resolution"] = {
            "currency": "BRL",
            "refund_lines": amounts,
            "recommended_refund_brl": float(sum(money(row["amount_brl"]) for row in amounts)),
        }

    async def refund(self, rows):
        policy = await self.policy("refund_sla")
        failed = [r for r in rows if r.get("status") == "failed"]
        if failed and len(failed) == len(rows) and policy.get("failed_refund"):
            lines = []
            for row in failed:
                fields = ("amount_brl", "refund_amount", "amount", "refund_value")
                amount = next((row[k] for k in fields if row.get(k) is not None), None)
                if amount is None or money(amount) <= 0 or not row.get("refund_id"):
                    return
                lines.append((row["refund_id"], money(amount)))
            self.decide(
                "refund_failed",
                "action_required",
                "REISSUE_REFUND",
                "payment_provider",
                lines=lines,
            )
        elif len(rows) == 1 and rows[0].get("status") in {"pending", "processing"}:
            row = rows[0]
            fields = ("requested_at", "created_at", "initiated_at")
            start = next((row[k] for k in fields if row.get(k)), None)
            received = self.case.get("received_at")
            if start and received and policy.get("pending_within_sla"):
                age = datetime.fromisoformat(received).date() - datetime.fromisoformat(start).date()
                if 0 <= age.days <= policy["processing_days"]:
                    self.decide("refund_pending", "no_action", "INFORM_REFUND_TIMELINE", "platform")

    async def delivery(self, order, items, oid):
        shipment = await self.read("shipment-agent", "get_shipment", order_id=oid)
        self.entities["shipment_ids"] = ids([shipment], "shipment_id")
        actual = shipment.get("delivered_at")
        estimate = order.get("order_estimated_delivery_date")
        if not actual or not estimate:
            return
        ledger = order.get("order_delivered_customer_date")
        if ledger and datetime.fromisoformat(ledger) != datetime.fromisoformat(actual):
            priority = await self.policy("data_sources")
            if "shipment" not in priority.get("delivery_date", "").lower():
                return
            self.result["data_conflicts"].append(
                {
                    "field": "delivered_at",
                    "sources": ["order", "shipment"],
                    "selected_source": "shipment",
                    "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
                }
            )
        rule = await self.policy("late_delivery")
        if not rule.get("definition"):
            return
        message = self.case.get("customer_message", "").lower()
        if "never received" in message or "not received" in message:
            # Tracking confirms delivery; it cannot establish who physically received the parcel.
            if shipment.get("status") == "delivered":
                self.decide("unsupported_claim", "no_action", "PROVIDE_DELIVERY_RECORD", "unknown")
            return
        if datetime.fromisoformat(actual).date() <= datetime.fromisoformat(estimate).date():
            self.decide("unsupported_claim", "no_action", "EXPLAIN_ON_TIME_DELIVERY", "unknown")
            return
        handed = shipment.get("handed_to_carrier_at")
        if not items or not handed or not rule.get("compensation"):
            return
        if any(not i.get("shipping_limit_date") for i in items):
            return
        latest = max(datetime.fromisoformat(i["shipping_limit_date"]) for i in items)
        sellers = self.entities["seller_ids"]
        if datetime.fromisoformat(handed) > latest:
            issue, party = "late_delivery_seller", "seller"
            owner = sellers[0] if len(sellers) == 1 else None
        else:
            issue, party = "late_delivery_logistics", "logistics_provider"
            owner = shipment.get("carrier_id")
        freight = sum(money(i["freight_value"]) for i in items)
        self.decide(
            issue,
            "action_required",
            "REFUND_FREIGHT",
            party,
            party_id=owner,
            lines=[(oid, freight)],
        )

    async def payment(self, order, items, oid):
        data = await self.read("payment-agent", "get_payments", order_id=oid)
        payments = data["payments"]
        self.entities["payment_references"] = ids(payments, "payment_reference")
        issue, amount = payment_issue(order, payments, items)
        if issue in {"canceled_order_paid", "unavailable_order_paid"}:
            policy = await self.policy("refund")
            if policy.get("refund_line_entity") == "order_id":
                self.decide(
                    issue,
                    "action_required",
                    "REFUND_FULL_AMOUNT",
                    "platform",
                    lines=[(oid, amount)],
                )
            return
        if not issue:
            return
        policy = await self.policy("payments")
        if issue == "valid_split_payment" and policy.get("split_payment"):
            self.decide(issue, "no_action", "EXPLAIN_SPLIT_PAYMENT", "unknown")
        elif issue == "payment_mismatch" and policy.get("overcharge"):
            self.decide(
                issue, "action_required", "REFUND_OVERCHARGE", "platform", lines=[(oid, amount)]
            )
        elif issue == "duplicate_charge" and policy.get("duplicate_capture"):
            seen = set()
            lines = []
            for payment in payments:
                if payment["status"] == "captured" and payment.get("authorization_id"):
                    pair = (payment["authorization_id"], money(payment["payment_value"]))
                    if pair in seen:
                        lines.append((payment["payment_reference"], pair[1]))
                    seen.add(pair)
            self.decide(
                issue,
                "action_required",
                "REFUND_DUPLICATE_CAPTURE",
                "payment_provider",
                lines=lines,
            )

    async def investigate(self):
        orders = self.case.get("referenced_order_ids", [])
        if len(orders) != 1:
            return
        oid = orders[0]
        order = await self.read("order-agent", "get_order", order_id=oid)
        if order.get("found") is False or order.get("order_id") != oid:
            return
        self.entities["order_ids"] = [oid]
        refunds = await self.read("refund-agent", "get_refunds", order_id=oid)
        if refunds.get("found") is False:
            return
        if refunds["refunds"]:
            await self.refund(refunds["refunds"])
            return
        data = await self.read("order-agent", "get_order_items", order_id=oid)
        items = data["items"]
        self.entities["item_ids"] = ids(items, "item_id")
        self.entities["seller_ids"] = ids(items, "seller_id")
        message = self.case.get("customer_message", "").lower()
        # Route late-arrival and nonreceipt complaints to carrier tracking.
        delivery_words = (
            "late",
            "delay",
            "deliver",
            "arriv",
            "freight",
            "shipping",
            "shipment",
            "after the promised date",
            "never received",
            "not received",
        )
        delivery_claim = any(word in message for word in delivery_words)
        if delivery_claim and order["order_status"] not in {"canceled", "unavailable"}:
            await self.delivery(order, items, oid)
        else:
            await self.payment(order, items, oid)

    def verify(self):
        result = self.result
        result["evidence_refs"] = self.refs.copy()
        assessment = result["assessment"]
        finance = result["financial_resolution"]
        total = money(finance["recommended_refund_brl"])
        valid = (
            sum(money(row["amount_brl"]) for row in finance["refund_lines"]) == total
            and (assessment["case_status"] == "action_required" or total == 0)
            and (
                assessment["case_status"] != "action_required" or bool(result["resolution_actions"])
            )
            and (assessment["primary_issue"] == "insufficient_evidence" or bool(self.refs))
        )
        if not valid:
            result = insufficient_evidence_output(
                self.cid, reason="VERIFICATION_FAILED", evidence_refs=self.refs
            )
        code = "PASS" if valid else "REVIEW"
        self.event(
            "verification_completed", "verifier", decision_code=code, evidence_refs=self.refs
        )
        return result


async def solve_case(case, gateway, trace):
    investigation = Investigation(case, gateway, trace)
    await investigation.investigate()
    return investigation.verify()
