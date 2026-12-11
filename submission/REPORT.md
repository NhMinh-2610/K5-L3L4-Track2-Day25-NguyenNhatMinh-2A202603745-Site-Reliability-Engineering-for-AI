# Báo cáo Day 25 · Độ tin cậy của gateway CSKH

**Nguyễn Nhật Minh · 2A202603745**

Máy đo dùng Intel Core i5-1235U (10 lõi, 12 luồng), Windows 11 26H2 build 26300, Python 3.13.14. Harness chạy trên localhost với seed 25. Các lượt so sánh dùng cùng lịch phát tải.

## Phần A · SLI, SLO và baseline

**A1.** Khả dụng là số request kết thúc với HTTP 200 chia cho toàn bộ request, kể cả request bị giới hạn. SLO là 99% trong 30 ngày. Với stream thành công, TTFT đo từ lúc gateway nhận request tới token đầu, gồm cả xếp hàng và retry. Mục tiêu p95 ≤ 800 ms bảo vệ thời gian người dùng chờ phản hồi. TPOT đo khoảng cách trung bình giữa hai token liên tiếp sau token đầu. Tăng slot có thể giảm chờ dù tốc độ decode từng stream giữ nguyên. Theo dõi thêm `good_rate` (200 **và** TTFT ≤ 800 ms trên mọi request) để thấy cả người dùng bị từ chối. [SLO](slo.json) · [Baseline](../results/baseline.json)

**A2.** Có 137 request, 137 thành công. TTFT p95 là phần tử thứ 131 sau khi sắp tăng dần, bằng **188,2 ms** và khớp trường `ttft_ms.p95`. TPOT p95 là 9,11 ms/token, availability đạt 100% và good rate đạt 100%. Đây là mẫu 15 giây. [Log từng request](../results/baseline.requests.jsonl) · [Tổng hợp](../results/baseline.json)

```python
import json
from pathlib import Path

rows = map(json.loads, Path("results/baseline.requests.jsonl").read_text(encoding="utf-8").splitlines())
ttft = sorted(r["ttft_ms"] for r in rows if r["status"] == 200)
print(ttft[int(0.95 * len(ttft))])  # cùng quy ước chỉ số với harness
```

**A3.** Cửa sổ có 30 × 24 × 60 = 43.200 phút. Budget 1% tương đương **432 phút** mất dịch vụ hoàn toàn nếu lưu lượng đều. Ở 300 req/phút, 12.960.000 request cho phép **129.600 request lỗi**. Khi lưu lượng biến thiên, phải đếm request thực tế để tính budget. [Mục tiêu 30 ngày](slo.json)

## Phần B · Resilience dưới chaos

**B1.** Mỗi ô ghi **tỷ lệ thành công / TTFT p95 (ms) / số lần gọi provider trên một request**. Các hàng từ starter đến bản tương tác lần lượt thêm từng hook. Hàng cuối thêm bucket, shedding và timeout. Dấu “—” nghĩa là không có stream thành công để đo TTFT.

| Thay đổi và bằng chứng | Lỗi 503 rải rác | Model chính sập | Giới hạn ITPM |
|---|---:|---:|---:|
| [Starter](../results/before/chaos.json) | 76,81% / 162,7 / 1,000 | 0% / — / 1,000 | 85,19% / 193,3 / 1,000 |
| [Retry tức thời, tối đa 2 lần gọi/model](../results/retry/chaos.json) | 91,3% / 176,1 / 1,188 | 0% / — / 2,000 | 85,19% / 197,4 / 1,148 |
| [Thêm full jitter và chờ retry-after](../results/backoff/chaos.json) | 94,2% / 261,4 / 1,232 | 0% / — / 2,000 | 88,89% / 1118,9 / 1,173 |
| [Thêm fallback-small](../results/fallback/chaos.json) | 100% / 169,3 / 1,290 | 100% / 129,7 / 3,000 | 91,36% / 2125,2 / 1,457 |
| [Thêm breaker theo model](../results/breaker/chaos.json) | 100% / 167,6 / 1,290 | 100% / 104,8 / 1,174 | 87,65% / 1143,5 / 1,210 |
| [Dừng retry 429 trên cùng model](../results/interactive/chaos.json) | 100% / 169,9 / 1,290 | 100% / 98,5 / 1,174 | 85,19% / 167,0 / 1,099 |
| [Bản cuối, thêm admission control và timeout 2 s](../results/chaos.json) | 100% / 167,6 / 1,290 | 100% / 98,1 / 1,174 | 76,54% / 309,4 / 0,864 |

Khi model chính sập, fallback phục hồi dịch vụ nhưng vẫn phải trả giá cho mỗi lần thử model chính. Breaker mở sau 4 lỗi liên tiếp, chờ 2 giây rồi chỉ cho một request thăm dò. Probe thành công đóng mạch, probe lỗi mở lại. Nhờ đó lượt cuối chỉ gọi provider 81 lần cho 69 request dù 100% số stream thành công dùng model nhỏ. Chuyển model có thể làm giảm chất lượng câu trả lời. Lab chỉ đo độ tin cậy. [Log outage](../results/chaos-outage.requests.jsonl) · [Thống kê theo kịch bản](../results/chaos.json)

**B2.** Cho phép một lần thử lại trên mỗi model khi gặp 502 (phản hồi upstream hỏng), 503 (tạm hết năng lực) hoặc 504 (timeout). Full jitter chọn đều từ 0 đến 50 ms ở lần retry đầu, trần tăng gấp đôi tới 200 ms nếu tăng số lần thử. Gateway đặt timeout I/O 2 giây để giải phóng một kết nối bị treo. Với 400, 401, 403 hay 404, gửi lại cùng payload và quyền truy cập chỉ lặp lại lỗi. Thao tác có tác dụng phụ cần khóa idempotency và chỉ replay khi biết có thể làm an toàn. [Policy](policy.py) · [So sánh retry](../results/retry/chaos.json)

**B3.** Thử riêng việc chờ `retry-after` cộng jitter nâng số thành công ở kịch bản ITPM từ 69 lên 72/81, nhưng p95 lên 1118,9 ms. Chỉ 82,72% request còn tốt. Header ít nhất 1 giây đã vượt SLO 800 ms. Bản tương tác bỏ retry 429 trên cùng model. Gateway vẫn có thể thử fallback với cùng quota theo key. Lượt cuối có 62/81 thành công và p95 309,4 ms. Trong 19 request lỗi, 4 trả 429 và 15 trả 503 với reason=breaker_open. Gateway ghi cả lỗi quota vào breaker theo model, trong khi quota provider dùng chung theo key. Đây là chi phí của việc ngắt sớm. Lượt chạy lại độc lập đạt 69/81 và p95 191,1 ms, cho thấy kết quả còn phụ thuộc thứ tự hoàn thành đồng thời. [Log quota](../results/chaos-ratelimit.requests.jsonl) · [Chạy lại](../results/recheck/chaos.json) Với job nền có deadline dài hơn, có thể chờ đủ header trước khi gửi lại. [Starter](../results/before/chaos.json) · [Thử chờ](../results/backoff/chaos.json) · [Bản cuối](../results/chaos.json)

## Phần C · Công bằng giữa tenant và load shedding

**C1.** Với 6 slot, công suất ước tính bảo thủ 14,75 req/s từ thời gian trung bình (mục D2). Dành 9 req/s cho tải kéo dài của mỗi tenant cho phép một tenant bận chia sẻ với `shop` ở 5 req/s. Bucket chứa 15 request, tương đương 1,67 giây nạp, để hấp thụ đợt đến dồn. Ở baseline, cấu hình thử 8 req/s, burst 10 đã trả 429 cho 15/137 request. Cấu hình cuối trả 200 cho 137/137. Với W≈0,407 s và TTFT trung bình 0,133 s, giới hạn chờ còn khoảng 0,667 s. Ước lượng C≈6+6×0,667/0,407≈15,8. Chọn 13 in-flight để dự phòng dao động, rồi xác nhận bằng p95 689,5 ms ở tải 28 req/s. Khi nhiều tenant dùng hết định mức, shedding giữ hàng chờ chung hữu hạn. [Lượt chỉnh bucket](../results/tuning/baseline.json) · [Baseline cuối](../results/baseline.json) · [Ramp](../results/ramp.csv)

**C2.** `noisy` gửi 30 req/s, `shop` gửi 5 req/s. Bảng tính good rate trên toàn bộ request của từng tenant.

| Tenant | Good rate trước → sau | TTFT p95 trước → sau (ms) | HTTP 200 / 429 / 503 sau |
|---|---:|---:|---:|
| shop | 11,11% → 97,22% | 9957,1 → 458,9 | 35 / 0 / 1 |
| noisy | 4,59% → 31,15% | 9910,3 → 493,2 | 95 / 201 / 9 |

Bucket loại lưu lượng vượt quota trước khi gọi provider. Khi giới hạn in-flight đã đầy, gateway trả 503 ngay. Trong lượt fairness cuối, 10 request bị shed, tốn 1,5 ms ở p95 và đều có 0 lần gọi provider. Các lần từ chối vẫn tiêu availability budget, nhưng chỗ trong hàng chờ được giữ cho các stream có thể trả token đúng hạn. [Trước](../results/before/fairness.json) · [Sau](../results/fairness.json) · [Log quyết định](../results/fairness.requests.jsonl)

**C3.** Ba replica dùng bucket cục bộ sẽ cho cùng tenant tới 27 req/s và burst 45 nếu tải rải đều. Trong production, lưu bucket theo tenant ở Redis. Một script Lua lấy giờ Redis, nạp theo thời gian đã trôi, kiểm tra và trừ quota trong cùng thao tác. Với LLM, tính phí input thực và dự trữ output theo `max_tokens`, rồi hoàn phần chưa dùng khi stream kết thúc. Dùng request ID để đối soát một lần khi timeout hoặc retry. [Các trường usage trong span](../results/baseline.spans.jsonl)

## Phần D · Capacity, đầu gối và định luật Little

**D1.** Ramp dùng lịch Poisson open-loop. Request mới tiếp tục đến khi request trước còn chờ, nên thấy được hàng đợi mà phép thử chờ từng phản hồi dễ bỏ sót. Harness gọi bậc đầu có `good_rate < 0,99` là đầu gối. Kết quả là **16 req/s trước, 16 req/s sau**.

| Tải chào (req/s) | 4 | 8 | 12 | 16 | 20 | 24 | 28 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Goodput trước (req/s) | 3,50 | 6,33 | 11,83 | 14,33 | 5,17 | 2,00 | 2,33 |
| Goodput sau (req/s) | 3,50 | 6,33 | 11,83 | 16,50 | 16,17 | 16,33 | 16,67 |

Ở 28 req/s, goodput giữ **16,67/16,67 = 100%** của đỉnh. Tại cùng bậc, p95 từ 7061,6 còn 689,5 ms, còn tỷ lệ thành công cuối là 56,5%. Admission control bảo vệ thông lượng request tốt khi quá tải. [Ramp trước](../results/before/ramp.csv) · [Ramp sau](../results/ramp.csv) · [Định nghĩa đầu gối và đỉnh](../results/ramp_meta.json)

**D2.** Little dùng số trung bình. Tính trên 137 stream baseline, TTFT trung bình **133,10 ms**, phần decode trung bình **273,55 ms**, nên W xấp xỉ **0,40665 s**. Tổng thời gian request trung bình là 0,40746 s. Với λ=137/15=9,13 req/s, L≈λW=**3,71 request**, phù hợp với tải chưa dùng hết 6 slot. Nếu 6 slot cùng bận, công suất bảo thủ khoảng 6/0,40665=**14,75 req/s**. W này gồm chờ và overhead gateway nên cao hơn thời gian chiếm slot thuần. Mô hình lý tưởng của provider có W=0,12+31×0,008=0,368 s, tương ứng 16,30 req/s. Đỉnh ngắn hạn 16,67 req/s gần giá trị này, λW≈6,13 slot. Ramp tính số request tốt chia cho 6 giây phát tải và tính cả stream kết thúc sau bậc, nên có sai lệch biên. [Log để tính trung bình](../results/baseline.requests.jsonl) · [Thông lượng](../results/ramp.csv)

```python
from statistics import mean

ok = [r for r in map(json.loads, Path("results/baseline.requests.jsonl")
                    .read_text(encoding="utf-8").splitlines()) if r["status"] == 200]
w = mean(r["ttft_ms"] + (r["output_tokens"] - 1) * r["tpot_ms"] for r in ok) / 1000
print(w, 6 / w, len(ok) / 15 * w)
```

**D3.** Bậc cao nhất thỏa cả hai SLO và good rate ≥ 99% là 12 req/s. Giả sử ba tenant chia đều 20 req/s mỗi tenant, cùng phân bố prompt và độ dài stream, chọn **6 provider và 6 gateway** theo cặp như phép đo. Tối thiểu cần ⌈60/12⌉ = 5 cặp hoạt động, thêm một cặp dự phòng để mất một cặp vẫn phục vụ 60 req/s. Mỗi provider phải có 6 slot chính độc lập và đủ quota token. Khi còn 5 cặp, mỗi cặp nhận 12 req/s, gồm 4 req/s mỗi tenant, dưới giới hạn 9 req/s cục bộ. Nếu dùng bucket phân tán, cấp tổng quota ít nhất 20 req/s mỗi tenant và burst tương ứng. Nếu lưu lượng tập trung vào một tenant thì phải tính lại quota. Lab đo một cặp nên số gateway là phương án triển khai, chưa phải giới hạn CPU đo riêng. [Các bậc tải](../results/ramp.csv)

## Phần E · Cảnh báo và vận hành

**E1.** Burn = (tổng lỗi / tổng request trong cửa sổ) / 0,01. Mỗi phút, cả cửa sổ dài và ngắn phải **cùng vượt** ngưỡng. Cửa sổ dài tích lũy tác động, cửa sổ ngắn xác nhận lỗi còn tiếp diễn. Với lưu lượng đều, phần budget dùng hết ở ngưỡng bằng burn × thời lượng cửa sổ dài / 720 giờ.

| Luật | Dài / ngắn | Budget ở ngưỡng | Replay 30 ngày |
|---|---|---:|---|
| Page nhanh | 60 / 5 phút | 14,4 × 1/720 = 2% | `fast_burn` page sau 34 phút |
| Page chậm | 360 / 30 phút | 6 × 6/720 = 5% | `slow_burn` page sau 273 phút |
| Ticket | 4.320 / 360 phút | 1 × 72/720 = 10% | `chronic` tạo ticket sau 2.200 phút, không page |

`blip` có 30% lỗi trong 3 phút và không gây page. Page ngoài sự cố giảm từ 5 về 0. Replay tính budget thực trên tổng request 30 ngày và trừ lỗi nền, vì thế giờ cao điểm có trọng số lớn hơn. [Luật](alerts.json) · [Replay trước](../results/before/alerts.json) · [Replay cuối](../results/alerts.json)

**E2. Runbook khi nhận `page-fast`**

1. **Xác nhận tác động.** Ghi phút bắt đầu, tổng request và lỗi theo tenant. Đối chiếu burn 5 phút và 60 phút, cùng vượt 14,4× tương ứng hơn 14,4% request lỗi ở mỗi cửa sổ. Kiểm tra cả availability, good rate và TTFT p95.
2. **Khoanh vùng.** Nhóm log theo `tenant`, `status`, `reason`, `model`, `fallback` và `attempts`. So số provider call/request, TTFT và TPOT. Ghép `correlation_id` với `trace_id`. Phân biệt 429 do `tenant_rate_limit`, 503 do `shed` và lỗi upstream. Kiểm tra gateway qua `/readyz`, provider qua `/healthz` và `/admin/stats`. [Log](../results/fairness.requests.jsonl) · [Ví dụ span](../results/baseline.spans.jsonl)
3. **Giảm thiểu theo dấu hiệu.** Nếu lỗi tập trung ở model chính, xác nhận fallback còn slot và quota, chuyển một phần tải rồi kiểm tra success và chất lượng. Nếu một tenant chiếm quota, hoãn batch và giữ shedding. Production cần cấu hình riêng quota tenant. Trong lab, tenant_rate_per_s áp dụng chung nên khi hạ giá trị phải đo lại shop.good_rate để kiểm tra tác động. Nếu amplification tăng, hạ số retry. Ghi thời điểm từng thay đổi, hoàn tác bước vừa làm nếu good rate giảm.
4. **Escalate và đóng.** Báo người phụ trách provider ngay khi cả hai model lỗi, hoặc sau một cửa sổ 5 phút nếu burn ngắn và tác động không giảm. Giữ người trực tới khi burn 5 phút dưới ngưỡng, hai cửa sổ 5 phút liên tiếp đạt ≥99% thành công và TTFT p95 ≤800 ms. Chờ page tự clear, trả tải theo từng bước và ghi budget thực dùng.

<div style="break-before: page; page-break-before: always;"></div>

**E3. Postmortem ngắn · `fast_burn`**

- **Tác động.** Replay mô phỏng 25% lỗi trong 60 phút. Sau khi trừ nền, sự cố tiêu **4,66% budget khả dụng cả tháng**. Dữ liệu replay gộp toàn dịch vụ, chưa đủ để quy lỗi cho một tenant hay model.
- **Timeline.** Phút 7.800 (T+0) bắt đầu tăng lỗi. Phút 7.834 (T+34) phát page. Phút 7.860 (T+60) kết thúc khoảng lỗi được tiêm. Thời điểm kết thúc do kịch bản quy định. Replay không ghi nhận hành động của người trực.
- **Nguyên nhân giả định.** Một phần capacity upstream có thể đã mất trong giờ cao điểm. Để kiểm chứng, cần đối chiếu lỗi theo model, số slot bận và fallback share cùng thời điểm. Replay chỉ xác nhận chuỗi tỷ lệ lỗi.
- **Điều làm tốt và khoảng trống.** Hai cửa sổ phân biệt được sự cố kéo dài với `blip`, tránh đánh thức người trực vì nhiễu. Đổi lại, 34 phút đầu xảy ra trước khi page tới, và dữ liệu gộp hạn chế chẩn đoán.
- **Hành động.** Chủ sở hữu nhóm gateway, hạn 7 ngày, bổ sung dashboard theo tenant/model và kiểm tra truy vết một request lỗi. Chủ sở hữu SRE lead phối hợp nhóm provider, hạn 14 ngày, diễn tập mất model, đo thời gian chuyển fallback và phát lại 30 ngày lịch sử. Tiêu chí nghiệm thu gồm phát page đúng hai sự cố, không page `blip`, không page ngoài sự cố. [Bằng chứng replay](../results/alerts.json)

## Ghi chú dùng AI

Codex hỗ trợ viết policy, cấu hình cảnh báo và báo cáo, thực hiện các lượt đo bằng harness gốc. Số liệu được đối chiếu với JSON/CSV, p95 được tính lại từ log từng request, và các điều kiện R1–R5 được kiểm tra cùng fingerprint của bài nộp.

Kiểm tra độc lập bằng harness sạch cũng đạt các ngưỡng R2–R5, với shop.good_rate=94,44%. Bộ smoke test gốc có 3/5 test đạt, hai assertion còn lại kỳ vọng outage trả 503 và blip gây page. Bài nộp hiện trả 200 qua fallback và lọc blip theo rubric. [Fairness chạy lại](../results/recheck/fairness.json) · [Chaos chạy lại](../results/recheck/chaos.json) · [Ramp chạy lại](../results/recheck/ramp.csv) · [Alerts chạy lại](../results/recheck/alerts.json)
