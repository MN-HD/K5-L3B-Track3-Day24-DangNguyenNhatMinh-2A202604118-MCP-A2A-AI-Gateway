# Báo cáo Day 24 · Track 3 · Đặng Nguyễn Nhật Minh · 2A202604118

Fork: https://github.com/MN-HD/K5-L3B-Track3-Day24-DangNguyenNhatMinh-2A202604118-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `ae79094`.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Gateway chạy cục bộ, không tiêm lỗi; dự kiến mọi lời gọi thành công ngay lần đầu. |
| `fault=0.05` | Khoảng 26 | 0 | Với khoảng 500 lời gọi riêng biệt, dự kiến có khoảng 500 × (0,05 + 0,05²) lượt thử lại. Ba lần lỗi liên tiếp hiếm gặp. |
| `fault=0.2` | Khoảng 120 | Khoảng 4 | Với cùng số lời gọi, dự kiến có khoảng 500 × (0,2 + 0,2²) lượt thử lại. Khoảng 4 lời gọi có thể hết cả ba lượt; số case fallback phụ thuộc lời gọi nào bị lỗi. |

**Đối chiếu sau thí nghiệm.** Ở mức lỗi 0%, cả hai dự đoán đều đúng. Ở mức 5%, số lần retry thực tế là 21 so với dự đoán khoảng 26, và không case nào phải fallback. Ở mức 20%, số lần retry là 103 so với dự đoán khoảng 120; có 3 case fallback so với dự đoán khoảng 4. Dự báo ban đầu dùng giả định 500 yêu cầu. Workflow thực tế phát sinh 434 yêu cầu ở mức 0% và 5%, còn 425 ở mức 20% vì ba case dừng sớm. Lỗi được tiêm ngẫu nhiên nên số lần retry cũng dao động giữa các lượt chạy.

## 1. Thí nghiệm độ bền

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | a2989a460fc7 | 434 | 434 | 0 | 0 | 0 |
| fault=0.05 | a2989a460fc7 | 434 | 455 | 21 | 0 | 0 |
| fault=0.2 | a2989a460fc7 | 425 | 528 | 103 | 3 | 3 |

Mỗi điều kiện xử lý 100 case. Ở mức 5%, cả 21 lần gọi bổ sung đều là retry: 455 − 434 = 21. Client phục hồi được mọi lỗi tạm thời trong lượt này. Ở mức 20%, 528 − 425 = 103 lượt gọi bổ sung; ba yêu cầu vẫn gặp lỗi 503 sau cả ba lần thử. Trong cả ba điều kiện, `cache_hits` bằng 0. Chênh lệch giữa `server_calls` và `requests` ở đây xuất phát từ retry.

| Case fallback ở mức 20% | Tool hết lượt thử | Kết luận ở lần `final` không tiêm lỗi |
|---|---|---|
| `L3A_MOCK_010` | `get_order_items` | `unavailable_order_paid` |
| `L3A_MOCK_041` | `get_refunds` | `unsupported_claim` |
| `L3A_MOCK_077` | `get_order` | `duplicate_charge` |

Khi hết lượt thử, CLI ghi `insufficient_evidence`, confidence 0,2 và đề xuất hoàn 0 BRL cho case đó rồi tiếp tục xử lý các case sau. Vì vậy, riêng với `L3A_MOCK_077`, lỗi truy vấn đơn hàng ở mức 20% đã ngăn hệ thống nhận diện khoản trừ trùng mà lần `final` phát hiện. Lần `final` dùng cùng workflow, có 434 yêu cầu, 434 lần gọi server, 0 retry và 0 fallback.

## 2. So sánh naive và resilient trong mô phỏng

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Trong kịch bản `server_503_twice`, bản naive dừng sau một lần gọi server. Bản resilient nhận diện lỗi tạm thời, thử lại hai lần và hoàn tất kịch bản với tổng cộng bốn lần gọi. Trong `duplicate_calls`, số lần gọi server giảm từ 5 xuống 2 nhờ ba lần khử trùng lặp theo khóa tạo từ case, tool và tham số. Các kịch bản LLM trong bảng thuộc trình mô phỏng offline; workflow xử lý 100 khiếu nại dùng luật xác định.

## 3. Phân tích ba case

### 3.1. Thiếu bằng chứng về đơn hàng · `L3A_MOCK_007`

> I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?

Khách nói đã thanh toán. `get_order` trả `found=false` trong phạm vi case. Ref này chứng minh nguồn đơn hàng không tìm được bản ghi. Nó cũng không đủ để kết luận khách chưa từng trả tiền. Coordinator chuyển sang kiểm tra thủ công và để trách nhiệm là `unknown`.

Kết luận cuối là `insufficient_evidence`, trạng thái `needs_investigation`, confidence 0.20, số tiền đề xuất hoàn 0.00 BRL.

| Agent | Tool | Evidence trong ZIP cuối |
|---|---|---|
| `order-agent` | `get_order` | `ev_MOCK_WnyVs4ewPk6ytTxNmdwMiIxSm_gZVZSU` |

### 3.2. Hai nguồn ghi nhận mốc giao hàng khác nhau · `L3A_MOCK_021`

> Order be8e82214fcaada34c6b645f54e20737 arrived 22 days late. I want compensation.

Khách khai giao trễ 22 ngày. Agent phát hiện `delivered_at` của nguồn đơn hàng và vận chuyển mâu thuẫn. Policy `data_sources` ưu tiên tracking của hãng vận chuyển. Agent dùng ngày lịch để xác định giao trễ và dùng thời điểm bàn giao so với hạn gửi muộn nhất của các item để xác định trách nhiệm thuộc `carrier_loggi`. Policy `late_delivery` cho hoàn tổng phí vận chuyển 14,10 BRL. Con số 22 ngày là lời khai của khách.

Kết luận cuối là `late_delivery_logistics`, trạng thái `action_required`, confidence 0.95, số tiền đề xuất hoàn 14.10 BRL.

| Agent | Tool | Evidence trong ZIP cuối |
|---|---|---|
| `order-agent` | `get_order` | `ev_MOCK_m6o7ka9Px3in4C3PEbgwd8s51cJjGNH6` |
| `refund-agent` | `get_refunds` | `ev_MOCK_bWBi3fo06PkIGEaGTQR_UdSgwayyO-50` |
| `order-agent` | `get_order_items` | `ev_MOCK_JrYvwCusxIwn-220KChkwzFgCRb6eM73` |
| `shipment-agent` | `get_shipment` | `ev_MOCK_ouLdBJPpGKN3Mw6A8uKKMBaRBiySkvEK` |
| `policy-agent` | `get_policy` | `ev_MOCK_steHXSZk19TjCTCeRfSAmUtBc1SYdqBM` |
| `policy-agent` | `get_policy` | `ev_MOCK_m7NJn3KGQl6kpfz43rfFmxGWRJ8Ewy3J` |

### 3.3. Case định tuyến sai trong lần phát triển đầu · `L3A_MOCK_002`

> My package for order 13c0445b9e1b9ebf53dc83fce3600a36 came way after the promised date. Not acceptable.

Ở lần `dev`, cụm “came way after the promised date” không khớp danh sách từ khóa giao hàng. Coordinator chuyển case sang nhánh thanh toán và trả `insufficient_evidence`. Tôi bổ sung cụm chỉ giao sau ngày hẹn để agent vận chuyển truy vấn tracking. Sau khi đối chiếu mốc giao, hạn bàn giao và chính sách, hệ thống xác định `carrier_loggi` chịu trách nhiệm và đề xuất hoàn 23,70 BRL phí vận chuyển. Trên cùng 100 case không tiêm lỗi, số case thiếu bằng chứng giảm từ 24 ở `dev` xuống 9 ở `dev-routing-fix`. Hai lượt này được giữ trong CSV để ghi nhận lý do chạy lại. Với cách diễn đạt mới, định tuyến bằng từ khóa vẫn có thể bỏ sót.

Kết luận cuối là `late_delivery_logistics`, trạng thái `action_required`, confidence 0.95, số tiền đề xuất hoàn 23.70 BRL.

| Agent | Tool | Evidence trong ZIP cuối |
|---|---|---|
| `order-agent` | `get_order` | `ev_MOCK_AfyN7_PwNDQyLuKz2C7c81Vk_2_yIZU2` |
| `refund-agent` | `get_refunds` | `ev_MOCK_GH2cq8WloWIILth8-X0chooKfXNQ2EDw` |
| `order-agent` | `get_order_items` | `ev_MOCK_96ae4VMume1nUB-qa8sxUoLnRNae3vpb` |
| `shipment-agent` | `get_shipment` | `ev_MOCK_easoEHOxVlKQOe4CcErRdtFnLskFkOHu` |
| `policy-agent` | `get_policy` | `ev_MOCK_yRJpSnzVSBXRv872UqmYMUjAHslLlNiZ` |

## 4. Giới hạn

| Thành phần mô phỏng | Hệ quả khi diễn giải kết quả |
|---|---|
| Đơn hàng dựa trên Olist, có bổ sung sự cố thanh toán, hoàn tiền và xung đột nguồn | Tần suất từng loại lỗi trong 100 case không ước lượng được tần suất ngoài thực tế. |
| Lời khiếu nại sinh từ mẫu câu | Cách sửa ở case 002 xử lý được mẫu đã thấy. Muốn đánh giá khả năng tổng quát hóa phải thử trên cách diễn đạt mới. |
| Gateway chạy local, lỗi 503 được tiêm ngẫu nhiên | Kết quả 3 fallback ở mức 20% thuộc một lượt chạy. Sự cố kéo dài hoặc nhiều nguồn lỗi đồng thời có thể cho kết quả khác. |
| Scorer đối chiếu với đáp án của bài | Output đúng schema và trace hợp lệ chưa chứng minh mọi quyết định nghiệp vụ đều đúng. Confidence 0,95 do luật gán và chưa được hiệu chỉnh trên khiếu nại thực. |

## 5. Ghi nhận hỗ trợ

Tôi dùng ChatGPT/Codex để đọc yêu cầu, tạo lệnh PowerShell, hỗ trợ viết workflow, phát hiện lỗi định tuyến từ log và soạn báo cáo tiếng Việt. Tôi chạy các thí nghiệm trên máy Windows với key cá nhân. Số liệu lấy từ `results/runs.csv` và `day24 simulate`; các ref trong mục 3 lấy từ ZIP của lần `final`. Tài liệu đã sử dụng gồm README, `docs/GUIDE.md`, `docs/resilience.md`, `CHECKPOINTS.md`, `RUBRIC.md`, `RULES.md` và `SUBMISSION.md`.

## 6. Bonus

Bản nộp này thực hiện phần bắt buộc.
