import time
import json
import urllib.request
import serial
import serial.tools.list_ports

JETSON_IP = "192.168.1.14"
JETSON_URL = f"http://{JETSON_IP}:5000"
SERIAL_PORT = "AUTO"
BAUD_RATE = 115200
POLL_INTERVAL_SEC = 0.12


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


def parse_horizontal_levels(levels_raw: str):
    parts = levels_raw.split(",")
    if len(parts) != 6:
        return None
    f1, d1 = int(parts[0]), float(parts[1])
    f2, d2 = int(parts[2]), float(parts[3])
    f3, d3 = int(parts[4]), float(parts[5])
    return {
        "levels_raw": levels_raw,
        "bins": {
            "PLASTIC": {"full": bool(f1), "percent": 100 if f1 == 1 else 0, "dist_cm": d1},
            "PAPER_CARDBOARD": {"full": bool(f2), "percent": 100 if f2 == 1 else 0, "dist_cm": d2},
            "METAL_GLASS": {"full": bool(f3), "percent": 100 if f3 == 1 else 0, "dist_cm": d3},
        },
    }


def main():
    port = find_esp32_port()
    if not port:
        print("[LỖI] Không tìm thấy cổng Serial của ESP32-S3!")
        return

    try:
        ser = serial.Serial(port, BAUD_RATE, timeout=0.05)
    except serial.SerialException as e:
        print(f"[LỖI MỞ CỔNG {port}] {e}")
        return

    print(f"[BRIDGE] Đã kết nối ESP32-S3 tại {port} ({BAUD_RATE} bps) <-> Jetson {JETSON_URL}")
    time.sleep(1.5)
    ser.write(b"GET_LEVELS\n")

    esp32_ready = True
    last_poll_time = 0.0

    while True:
        try:
            while ser.in_waiting > 0:
                raw_line = ser.readline().decode("utf-8", errors="ignore").strip()
                if not raw_line:
                    continue

                print(f"[ESP32 -> PC] {raw_line}")

                if raw_line.startswith("LEVELS:"):
                    levels_payload = raw_line.split(":", 1)[1].strip()
                    parsed = parse_horizontal_levels(levels_payload)
                    if parsed:
                        http_post("/api/levels", parsed)
                        b = parsed["bins"]
                        print(
                            f"[PC -> JETSON] Trạng thái 3 ngăn: "
                            f"Nhựa={'ĐẦY' if b['PLASTIC']['full'] else 'TRỐNG'} ({b['PLASTIC']['dist_cm']}cm) | "
                            f"Giấy={'ĐẦY' if b['PAPER_CARDBOARD']['full'] else 'TRỐNG'} ({b['PAPER_CARDBOARD']['dist_cm']}cm) | "
                            f"Kim loại={'ĐẦY' if b['METAL_GLASS']['full'] else 'TRỐNG'} ({b['METAL_GLASS']['dist_cm']}cm)"
                        )

                elif raw_line.startswith("ACK:SORTED:"):
                    esp32_ready = True
                    http_post("/api/ack_sorted", {"status": "sorted"})
                    print("[PC -> JETSON] ESP32 đã gạt xong -> Mở khóa Camera quét lượt tiếp theo")

                elif raw_line == "STATUS:READY":
                    esp32_ready = True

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