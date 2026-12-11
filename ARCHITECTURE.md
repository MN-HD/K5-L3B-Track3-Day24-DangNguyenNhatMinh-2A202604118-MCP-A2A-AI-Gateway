# Thiết kế hệ điều tra khiếu nại · Day 24 · Track 3

## 1. Luồng xử lý

CLI nạp lần lượt 100 case, ghi `case_received` rồi gọi `solve_case`. Mỗi case tạo một `Investigation` riêng. Coordinator truy vấn đơn hàng trước, kiểm tra lịch sử hoàn tiền, rồi lấy item và chọn nhánh vận chuyển hoặc thanh toán khi cần. Policy agent đọc chính sách liên quan. Verifier kiểm kết quả trước khi CLI kiểm schema, ghi output và phát `case_finalized`.

## 2. Phân công agent

| Actor | Dữ liệu nhận | Công việc và bàn giao |
|---|---|---|
| Coordinator | `case_id`, các order ID được tham chiếu, lời khách | Kiểm số lượng đơn được tham chiếu; dùng nội dung khiếu nại để chọn nhánh; tổng hợp kết quả. |
| Order agent | Order ID thuộc case | `get_order`, `get_order_items`; trả trạng thái, item, seller, giá, phí vận chuyển và hạn bàn giao. |
| Refund agent | Order ID | `get_refunds`; trả lịch sử và trạng thái hoàn tiền để tránh đề xuất hoàn mới khi đã có giao dịch cần xử lý. |
| Payment agent | Order ID, item đã xác minh | `get_payments`; so các capture theo authorization và số tiền, đối chiếu tổng tiền hàng cộng phí vận chuyển. |
| Shipment agent | Order ID, item và mốc giao dự kiến | `get_shipment`; kiểm ngày đến, thời điểm bàn giao và carrier ID. |
| Policy agent | Chủ đề cần giải quyết | `get_policy`; cung cấp quy định hoàn tiền, thanh toán, SLA hoặc ưu tiên nguồn. |
| Verifier | Assessment, danh sách ref và dòng hoàn tiền | Kiểm các điều kiện ở mục 6; ghi `verification_completed`. |

Đây là các vai trò trong cùng một tiến trình Python. Mỗi vai trò gọi tool tại nhánh tương ứng trong code; server thực thi phạm vi truy cập theo case.

## 3. Giao tiếp và điều phối

Mỗi lần giao việc mang `case_id`, tên actor đích và mã quyết định từ tên tool. Lời gọi MCP truyền `case_id` cùng `order_id` hoặc `topic`. Khi nhận evidence, agent ghi `tool_result_consumed` rồi `handoff` về coordinator cùng ref. `case_id` nối chuỗi sự kiện từ đầu đến cuối. Coordinator dùng các nhánh tuần tự có điểm trả về rõ ràng; retry có giới hạn ở gateway.

## 4. Vòng đời bằng chứng

MCP client kiểm schema evidence trước khi trả dữ liệu cho agent. Mỗi `Investigation` giữ danh sách ref riêng, khử trùng lặp trong case. Kết quả nghiệp vụ dùng dữ liệu của response: chẳng hạn, tiền trùng cần capture cùng authorization và số tiền; giao trễ cần tracking cùng mốc giao dự kiến. Output trích ref đã dùng. Khi đóng gói, công cụ đối chiếu các ref với audit. `day24 verify` kiểm cả key phát sinh ref. Cache gateway dùng khóa gồm case, tool và tham số, rồi xóa dữ liệu cache của case khi xử lý xong.

## 5. Xử lý lỗi

| Tình huống | Cách xử lý |
|---|---|
| Timeout, 429, 5xx hoặc lỗi tạm thời | Tối đa ba lần thử tổng cộng, timeout 60 giây mỗi lần, exponential backoff với jitter. Trong thí nghiệm thực tế server trả `503 service unavailable, try again`. Khi hết lượt, CLI ghi `FALLBACK_TOOL_TRANSIENT`, hạ confidence xuống 0,2 và tiếp tục case sau. |
| Response hợp lệ có `found=false` | Đây là bằng chứng có ref. Ví dụ case 007 không tìm được đơn; solver giữ ref và chuyển sang kiểm tra thủ công. |
| Lỗi gateway phân loại `not_found` hoặc `invalid_response` | Không retry lỗi loại này. Nếu `gateway.call` phát `GatewayError`, CLI sinh output an toàn và trace fallback tương ứng. |
| Nguồn giao hàng mâu thuẫn | Gọi `get_policy` với `data_sources`, ưu tiên shipment theo chính sách và ghi trường, hai nguồn, nguồn được chọn cùng mã xử lý trong `data_conflicts`. |
| Thiếu dữ liệu chuyên môn hoặc kết quả không nhất quán | Giữ `insufficient_evidence` khi thiếu điều kiện nghiệp vụ. Nếu kiểm tra nội bộ thất bại, verifier tạo kết quả `VERIFICATION_FAILED` và ghi `REVIEW`. |
| Lỗi LLM | Workflow chính dùng luật. Trình `simulate` kiểm riêng các trường hợp chuyển provider và rule fallback. |

## 6. Kiểm chứng trước khi nộp

Verifier trong workflow kiểm tổng dòng tiền theo hai chữ số thập phân, chỉ cho hoàn tiền khi trạng thái là `action_required`, yêu cầu hành động cho trạng thái này và yêu cầu có ref khi đưa ra kết luận nghiệp vụ. ID của item, payment và shipment được lấy từ response của case. CLI kiểm schema sau khi solver trả về, bao gồm khoảng confidence và dạng ID. Bước đóng gói và `verify` kiểm provenance và so output trong ZIP với output cuối trên đĩa. Kiểm tra schema không xác nhận độc lập bên chịu trách nhiệm hoặc độ chính xác của confidence; hai phần này phụ thuộc vào luật và dữ liệu nguồn.

## 7. Tái lập

Chạy trên Windows, CPU, Python 3.13.17. Phiên bản đã cài gồm `mcp` 2.3.0 và `pytest` 8.4.2; khoảng phiên bản khai báo nằm trong `pyproject.toml`. Workflow không dùng LLM, xử lý từng case tuần tự. CLI không cố định seed cho lỗi tiêm ngẫu nhiên, nên số retry có thể thay đổi giữa các lần chạy.

1. Cài môi trường bằng `pip install -e ".[dev]"`, cấu hình key cục bộ và chạy script tải dữ liệu.
2. Kiểm tra bằng `pytest -q`, `day24 validate-inputs` và `day24 mcp-tools` với mock server đang chạy.
3. Khởi động server riêng cho từng `--fault-rate` 0, 0.05, 0.2; trỏ `MCP_ENDPOINT` đến đúng server và chạy `day24 run --note` với nhãn điều kiện tương ứng. Chạy `day24 simulate` để đối chiếu offline.
4. Khởi động server mới không tiêm lỗi, chạy `day24 run --note "final"`, `day24 validate`, `day24 package` và `day24 verify --mssv 2A202604118`.

Workflow ghi trong CSV là `a2989a460fc7`. Lần cuối có 100 output, 1.602 sự kiện trace và 0 fallback.
