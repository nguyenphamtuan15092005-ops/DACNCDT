import time
import json
import urllib.request
import serial
import serial.tools.list_ports

JETSON_IP = "192.168.1.14"
JETSON_URL = f"http://{JETSON_IP}:5000"
SERIAL_PORT = "AUTO"  # Có thể điền cứng "COM5" nếu muốn
BAUD_RATE = 115200
POLL_INTERVAL_SEC = 0.12  # Kiểm tra lệnh từ Camera Real-time mỗi 120ms


def find_esp32_port():
    if SERIAL_PORT != "AUTO":
        return SERIAL_PORT
    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        desc = (p.description or "").lower()
        if any(k in desc for k in ["cp210", "ch340", "usb", "uart", "jtag", "esp32"]):
            return p.device
    return ports[0].device if ports else None


def http_get(path: str, timeout: float = 3.0):
    t0 = time.perf_counter()
    req = urllib.request.Request(f"{JETSON_URL}{path}", method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rtt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return data, rtt_ms


def http_post(path: str, payload: dict, timeout: float = 3.0):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{JETSON_URL}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    port = find_esp32_port()
    if not port:
        print("[LỖI] Không tìm thấy cổng Serial của ESP32-S3!")
        return

    try:
        ser = serial.Serial(port, BAUD_RATE, timeout=0.05)
    except serial.SerialException as e:
        print(f"[LỖI MỞ CỔNG {port}] {e}")
        print("-> Hãy tắt Serial Monitor của Arduino IDE hoặc đóng terminal đang chiếm cổng COM này rồi chạy lại!")
        return

    print(f"[BRIDGE] Đã kết nối ESP32-S3 tại {port} ({BAUD_RATE} bps) <-> Jetson {JETSON_URL}")
    time.sleep(1.5)

    # Yêu cầu ESP32-S3 đo và gửi mức đầy 3 ngăn ngay lúc vừa mở Bridge
    ser.write(b"GET_LEVELS\n")

    esp32_ready = True
    last_poll_time = 0.0

    while True:
        try:
            # 1. Đọc toàn bộ phản hồi từ ESP32-S3 gửi lên PC
            while ser.in_waiting > 0:
                raw_line = ser.readline().decode("utf-8", errors="ignore").strip()
                if not raw_line:
                    continue

                print(f"[ESP32 -> PC] {raw_line}")

                if raw_line.startswith("LEVELS:"):
                    levels_payload = raw_line.split(":", 1)[1].strip()
                    http_post("/api/levels", {"levels_raw": levels_payload})
                    print(f"[PC -> JETSON] Đồng bộ mức đầy 3 ngăn: {levels_payload}")

                elif raw_line.startswith("ACK:SORTED:"):
                    esp32_ready = True
                    http_post("/api/ack_sorted", {"status": "sorted"})
                    print("[PC -> JETSON] ESP32 đã gạt xong -> Mở khóa Camera quét lượt tiếp theo")

                elif raw_line == "STATUS:READY":
                    esp32_ready = True

            # 2. Khi ESP32 đang rảnh, hỏi Jetson xem Camera Real-time đã chốt được rác chưa
            now = time.time()
            if esp32_ready and (now - last_poll_time >= POLL_INTERVAL_SEC):
                last_poll_time = now
                res, rtt_ms = http_get("/api/next_sort")
                if res.get("has_cmd"):
                    pred_cls = res.get("class", "NOTHING")
                    if pred_cls in ("PLASTIC", "PAPER_CARDBOARD", "METAL_GLASS", "TRASH"):
                        esp32_ready = False
                        cmd_out = f"BIN:{pred_cls}\n"
                        ser.write(cmd_out.encode("utf-8"))
                        print(f"[JETSON -> PC -> ESP32] {cmd_out.strip()} (LAN RTT: {rtt_ms}ms)")

            time.sleep(0.02)

        except KeyboardInterrupt:
            print("\n[BRIDGE] Đã dừng cầu nối.")
            break
        except Exception as e:
            print(f"[CẢNH BÁO] Lỗi giao tiếp: {e}")
            time.sleep(0.5)

    ser.close()


if __name__ == "__main__":
    main()