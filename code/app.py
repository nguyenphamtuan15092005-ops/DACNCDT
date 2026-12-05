import os
import re
import csv
import time
import logging
import threading
from datetime import datetime
from collections import deque

import cv2
import numpy as np
import onnxruntime as ort
from flask import Flask, Response, render_template, jsonify, request

app = Flask(__name__)


class _QuietLogFilter(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        return "/api/status" not in msg and "/api/levels" not in msg


logging.getLogger("werkzeug").addFilter(_QuietLogFilter())

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE_DIR, "models")
LOG_DIR = os.path.join(BASE_DIR, "chapter5_logs")
IMG_LOG_DIR = os.path.join(LOG_DIR, "images")
INFER_CSV = os.path.join(LOG_DIR, "inference_and_cycle_log.csv")
RES_CSV = os.path.join(LOG_DIR, "resource_usage.csv")
INT_CSV = os.path.join(LOG_DIR, "integration_table53.csv")
SPEC_FILE = os.path.join(LOG_DIR, "system_specs.txt")

os.makedirs(IMG_LOG_DIR, exist_ok=True)

CLASSES = ["PLASTIC", "PAPER_CARDBOARD", "METAL_GLASS", "NOTHING"]
CLASS_LABELS_VI = {
    "PLASTIC": "Nhựa (Plastic)",
    "PAPER_CARDBOARD": "Giấy & Bìa (Paper)",
    "METAL_GLASS": "Kim loại & Thủy tinh",
    "NOTHING": "Khay trống (Nothing)",
}

LOGIT_BIAS = np.array([0.75, -0.65, 0.25, 0.0], dtype=np.float32)
EMPTY_DIST_CM = 38.0
FULL_DIST_CM = 20.0

MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
IMG_SIZE = 224


def now_with_tz() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def is_green_screen(frame: np.ndarray) -> bool:
    if frame is None or frame.size == 0:
        return True
    b, g, r = cv2.split(frame)
    mean_b, mean_g, mean_r = float(b.mean()), float(g.mean()), float(r.mean())
    if float(frame.std()) < 10.0 and (mean_g - mean_r > 25.0) and (mean_g - mean_b > 25.0):
        return True
    return False


def dist_to_percent(dist_cm: float, full_flag: int = 0) -> int:
    if full_flag == 1:
        return 100
    if dist_cm <= 0:
        return 0
    if dist_cm <= FULL_DIST_CM:
        return 100
    if dist_cm >= EMPTY_DIST_CM:
        return 0
    pct = (EMPTY_DIST_CM - dist_cm) / max(1.0, (EMPTY_DIST_CM - FULL_DIST_CM)) * 100.0
    return int(round(max(0.0, min(100.0, pct))))


class SmartBinServer:
    def __init__(self):
        self.lock = threading.Lock()
        self.csv_lock = threading.Lock()
        self._init_csv_files()

        self.available_models = self._scan_models()
        self.current_model_name = self.available_models[0] if self.available_models else None
        self.session = None
        self.input_name = None
        self.provider_name = "CPU"
        self.model_size_mb = 0.0
        self.model_input_shape = "(1, 3, 224, 224)"
        self.model_precision = "FP32"

        if self.current_model_name:
            self.load_model(self.current_model_name)

        self.hw_specs = self._collect_and_save_specs()

        # Trạng thái Camera
        self.camera_mode = "AUTO"
        self.camera_info = "Đang khởi tạo..."
        self._reopen_cam = False
        self.latest_frame = None
        self.last_snap_jpg = None

        # Trạng thái nhận diện gần nhất
        self.conf_threshold = 0.60
        self.last_class = "NOTHING"
        self.last_label = "Chưa có lệnh chụp"
        self.last_conf = 0.0
        self.last_probs = [0.0, 0.0, 0.0, 100.0]
        self.last_latency_ms = 0.0
        self.last_cycle_s = 0.0
        self.system_state = "Chờ tín hiệu cảm biến từ ESP32"

        self.pending_cycle = None

        # Số lượng rác - Mức độ đầy 3 ngăn thùng rác
        self.counts = {"PLASTIC": 0, "PAPER_CARDBOARD": 0, "METAL_GLASS": 0}
        self.levels = {
            "PLASTIC": {"percent": 0, "dist_cm": EMPTY_DIST_CM, "is_full": False},
            "PAPER_CARDBOARD": {"percent": 0, "dist_cm": EMPTY_DIST_CM, "is_full": False},
            "METAL_GLASS": {"percent": 0, "dist_cm": EMPTY_DIST_CM, "is_full": False},
        }
        self.history = deque(maxlen=15)

        # Tài nguyên hệ thống thời gian thực
        self.ram_used_mb = 0.0
        self.ram_total_mb = 0.0
        self.cpu_percent = 0.0

        self.running = True
        threading.Thread(target=self._camera_loop, daemon=True).start()
        threading.Thread(target=self._resource_monitor_loop, daemon=True).start()

    def _init_csv_files(self):
        if not os.path.exists(INFER_CSV):
            with open(INFER_CSV, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow([
                    "STT", "Thoi_gian_UTC7", "Nguon_kich_hoat", "Mo_hinh", "Backend",
                    "Nhan_du_doan", "Do_tin_cay (%)",
                    "P_PLASTIC (%)", "P_PAPER (%)", "P_METAL_GLASS (%)", "P_NOTHING (%)",
                    "AI_Latency (ms)", "Chu_trinh_he_thong (s)", "Muc_day_3_ngan", "Anh_ROI"
                ])
        if not os.path.exists(RES_CSV):
            with open(RES_CSV, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow([
                    "Thoi_gian_UTC7", "Giai_doan", "RAM_Used_MB", "RAM_Total_MB", "RAM_Percent", "CPU_Percent"
                ])
        if not os.path.exists(INT_CSV):
            with open(INT_CSV, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow([
                    "Thoi_gian_UTC7", "Hang_muc_Bang_5_3", "Chi_tiet_do", "Gia_tri_ghi_nhan", "Ket_qua"
                ])

    def _log_table53(self, item_name: str, detail: str, value_str: str, status: str = "ĐẠT"):
        with self.csv_lock:
            with open(INT_CSV, "a", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow([now_with_tz(), item_name, detail, value_str, status])

    def _collect_and_save_specs(self) -> dict:
        board = "Unknown Device"
        if os.path.exists("/proc/device-tree/model"):
            with open("/proc/device-tree/model", "rb") as f:
                board = f.read().decode("utf-8", errors="ignore").replace("\x00", "").strip()

        l4t = "N/A"
        if os.path.exists("/etc/nv_tegra_release"):
            with open("/etc/nv_tegra_release", "r") as f:
                l4t = f.readline().strip()

        specs = {
            "Board": board,
            "JetPack_L4T": l4t,
            "Timezone": datetime.now().astimezone().strftime("%Z (UTC%z)"),
            "ONNXRuntime_Version": ort.__version__,
            "Execution_Provider": self.provider_name,
            "Model_File": f"{self.current_model_name} ({self.model_size_mb} MB)",
            "Input_Shape_Batch": self.model_input_shape,
            "Precision": self.model_precision,
            "Confidence_Threshold": f"{int(self.conf_threshold * 100)}%",
            "Logit_Bias": str(LOGIT_BIAS.tolist()),
            "Bin_Calibration_CM": f"Empty={EMPTY_DIST_CM}cm, Full={FULL_DIST_CM}cm",
        }
        with open(SPEC_FILE, "w", encoding="utf-8") as f:
            for k, v in specs.items():
                f.write(f"{k}: {v}\n")
        return specs

    def _scan_models(self):
        if not os.path.exists(MODEL_DIR):
            return []
        files = [f for f in sorted(os.listdir(MODEL_DIR)) if f.endswith(".onnx") and "yolo" not in f.lower()]
        files.sort(key=lambda x: 0 if "efficientnet" in x.lower() else 1)
        return files

    def load_model(self, filename: str):
        path = os.path.join(MODEL_DIR, filename)
        if not os.path.exists(path):
            return False, f"Không tìm thấy {filename}"
        try:
            sess = ort.InferenceSession(path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        except Exception:
            sess = ort.InferenceSession(path, providers=["CPUExecutionProvider"])

        inp = sess.get_inputs()[0]
        size_mb = round(os.path.getsize(path) / (1024 * 1024), 2)

        with self.lock:
            self.session = sess
            self.input_name = inp.name
            self.current_model_name = filename
            self.model_size_mb = size_mb
            self.model_input_shape = str(inp.shape)
            self.model_precision = "FP32" if "float" in str(inp.type).lower() else str(inp.type)
            self.provider_name = "GPU (CUDA)" if "CUDA" in sess.get_providers()[0] else "CPU"
        self.hw_specs = self._collect_and_save_specs()
        return True, "OK"

    def _read_cpu_times(self):
        with open("/proc/stat", "r") as f:
            fields = [float(x) for x in f.readline().split()[1:]]
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0.0)
        return idle, sum(fields)

    def _read_ram_mb(self):
        mem = {}
        with open("/proc/meminfo", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    mem[parts[0].rstrip(":")] = int(parts[1])
        tot = round(mem.get("MemTotal", 0) / 1024.0, 1)
        avail = round(mem.get("MemAvailable", 0) / 1024.0, 1)
        used = round(tot - avail, 1)
        pct = round((used / max(1.0, tot)) * 100.0, 1)
        return used, tot, pct

    def _resource_monitor_loop(self):
        prev_idle, prev_total = self._read_cpu_times()
        sample_idx = 0
        while self.running:
            time.sleep(2.0)
            try:
                idle, total = self._read_cpu_times()
                cpu = round((1.0 - (idle - prev_idle) / max(1.0, total - prev_total)) * 100.0, 1)
                prev_idle, prev_total = idle, total
                used, tot, r_pct = self._read_ram_mb()

                with self.lock:
                    self.cpu_percent = cpu
                    self.ram_used_mb = used
                    self.ram_total_mb = tot

                sample_idx += 1
                phase = "STARTUP" if sample_idx <= 10 else "STEADY_STATE"
                with self.csv_lock:
                    with open(RES_CSV, "a", newline="", encoding="utf-8-sig") as f:
                        csv.writer(f).writerow([now_with_tz(), phase, used, tot, r_pct, cpu])
            except Exception:
                pass

    def _open_csi(self):
        gst = (
            "nvarguscamerasrc ! video/x-raw(memory:NVMM), width=1280, height=720, format=NV12, framerate=30/1 ! "
            "nvvidconv flip-method=0 ! video/x-raw, width=640, height=480, format=BGRx ! "
            "videoconvert ! video/x-raw, format=BGR ! appsink drop=1"
        )
        cap = cv2.VideoCapture(gst, cv2.CAP_GSTREAMER)
        if cap.isOpened():
            for _ in range(8):
                ok, frm = cap.read()
                if ok and frm is not None and not is_green_screen(frm):
                    return cap
                time.sleep(0.05)
            cap.release()
        return None

    def _open_usb(self, idx: int):
        gst = (
            f"v4l2src device=/dev/video{idx} ! video/x-raw, width=640, height=480 ! "
            "videoconvert ! video/x-raw, format=BGR ! appsink drop=1"
        )
        cap = cv2.VideoCapture(gst, cv2.CAP_GSTREAMER)
        if cap.isOpened():
            for _ in range(8):
                ok, frm = cap.read()
                if ok and frm is not None and not is_green_screen(frm):
                    return cap
                time.sleep(0.05)
            cap.release()

        cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 1)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            for _ in range(8):
                ok, frm = cap.read()
                if ok and frm is not None and not is_green_screen(frm):
                    return cap
                time.sleep(0.05)
            cap.release()
        return None

    def _init_camera(self):
        mode = self.camera_mode
        if mode == "CSI":
            c = self._open_csi()
            return c, ("CSI Camera" if c else "Lỗi CSI Camera")
        if mode == "USB0":
            c = self._open_usb(0)
            return c, ("USB Camera (/dev/video0)" if c else "Lỗi USB0")
        if mode == "USB1":
            c = self._open_usb(1)
            return c, ("USB Camera (/dev/video1)" if c else "Lỗi USB1")

        v4l_name = "/sys/class/video4linux/video0/name"
        if os.path.exists(v4l_name):
            with open(v4l_name, "r") as f:
                if any(k in f.read().lower() for k in ("imx", "vi-output")):
                    c = self._open_csi()
                    if c:
                        return c, "CSI Camera"

        for i in [0, 1]:
            c = self._open_usb(i)
            if c:
                return c, f"USB Camera (/dev/video{i})"
        c = self._open_csi()
        if c:
            return c, "CSI Camera"
        return None, "Không tìm thấy Camera"

    def _camera_loop(self):
        cap, info = self._init_camera()
        self.camera_info = info
        print(f"[CAMERA] {info}")

        while self.running:
            if self._reopen_cam:
                if cap:
                    cap.release()
                cap, info = self._init_camera()
                self.camera_info = info
                print(f"[CAMERA] Đổi nguồn -> {info}")
                self._reopen_cam = False

            if cap and cap.isOpened():
                ok, frame = cap.read()
                if ok and frame is not None:
                    with self.lock:
                        self.latest_frame = frame
                    time.sleep(0.02)
                    continue

            blank = np.full((480, 640, 3), 240, dtype=np.uint8)
            cv2.putText(blank, f"CAMERA: {self.camera_info}", (90, 240),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (80, 80, 80), 2)
            with self.lock:
                self.latest_frame = blank
            time.sleep(0.25)

    def _format_levels_str(self) -> str:
        p = self.levels["PLASTIC"]
        pa = self.levels["PAPER_CARDBOARD"]
        mg = self.levels["METAL_GLASS"]
        return (
            f"Nhựa:{p['percent']}%({p['dist_cm']}cm) | "
            f"Giấy:{pa['percent']}%({pa['dist_cm']}cm) | "
            f"KL/TT:{mg['percent']}%({mg['dist_cm']}cm)"
        )

    def update_levels(self, payload):
        """Nhận dữ liệu mức đầy 3 ngăn từ bridge_pc.py (rỗng 38cm, đầy 20cm)."""
        nums = []
        if isinstance(payload, dict):
            for v in payload.values():
                if isinstance(v, (int, float)):
                    nums.append(float(v))
                elif isinstance(v, str):
                    nums.extend(float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", v))
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, (int, float)):
                            nums.append(float(item))
        elif isinstance(payload, list):
            nums = [float(x) for x in payload if isinstance(x, (int, float))]

        cycle_completed = None
        levels_snapshot = ""

        with self.lock:
            keys = ["PLASTIC", "PAPER_CARDBOARD", "METAL_GLASS"]
            if len(nums) >= 6:
                for i, k in enumerate(keys):
                    flag = int(nums[i * 2])
                    dist = round(nums[i * 2 + 1], 1)
                    pct = flag if flag > 1 else dist_to_percent(dist, flag)
                    self.levels[k] = {
                        "percent": pct,
                        "dist_cm": dist,
                        "is_full": (flag == 1 or pct >= 85 or (0 < dist <= FULL_DIST_CM)),
                    }
            elif len(nums) >= 3:
                for i, k in enumerate(keys):
                    val = nums[i]
                    pct = dist_to_percent(val, 0) if val <= 50.0 else int(round(val))
                    self.levels[k] = {
                        "percent": pct,
                        "dist_cm": round(val, 1),
                        "is_full": (pct >= 85 or (0 < val <= FULL_DIST_CM)),
                    }

            levels_snapshot = self._format_levels_str()

            if self.pending_cycle is not None:
                elapsed = round(time.perf_counter() - self.pending_cycle["t0"], 2)
                if 1.0 <= elapsed <= 15.0:
                    cycle_completed = (self.pending_cycle["row_idx"], elapsed, self.pending_cycle["cls"])
                    self.last_cycle_s = elapsed
                    self.pending_cycle = None
                elif elapsed > 15.0:
                    self.pending_cycle = None

        if cycle_completed is not None:
            row_idx, cycle_s, sorted_cls = cycle_completed
            with self.csv_lock:
                with open(INFER_CSV, "r", encoding="utf-8-sig") as f:
                    rows = list(csv.reader(f))
                if 0 < row_idx < len(rows) and len(rows[row_idx]) >= 14:
                    rows[row_idx][12] = f"{cycle_s:.2f}"
                    rows[row_idx][13] = levels_snapshot
                    with open(INFER_CSV, "w", newline="", encoding="utf-8-sig") as f:
                        csv.writer(f).writerows(rows)

            self._log_table53(
                "Cơ cấu ba ngăn & Chu trình toàn phần",
                f"Phân loại {sorted_cls} -> Gạt servo -> Đo lại HC-SR04",
                f"Chu trình: {cycle_s:.2f}s | {levels_snapshot}"
            )
            print(f"[CYCLE] Hoàn tất chu trình {sorted_cls}: {cycle_s:.2f}s | {levels_snapshot}")

    def _preprocess(self, frame_bgr: np.ndarray) -> np.ndarray:
        h, w = frame_bgr.shape[:2]
        ch, cw = int(h * 0.75), int(w * 0.75)
        y1, x1 = (h - ch) // 2, (w - cw) // 2
        roi = frame_bgr[y1:y1 + ch, x1:x1 + cw]

        rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (IMG_SIZE, IMG_SIZE), interpolation=cv2.INTER_LINEAR)
        norm = (resized.astype(np.float32) / 255.0 - MEAN) / STD
        return np.transpose(norm, (2, 0, 1))[np.newaxis, ...].astype(np.float32)

    def capture_and_classify(self, source: str = "ESP32_SENSOR") -> dict:
        t_cycle_start = time.perf_counter()
        if source == "ESP32_SENSOR":
            time.sleep(0.35)

        with self.lock:
            frame = self.latest_frame.copy() if self.latest_frame is not None else None
            sess = self.session
            in_name = self.input_name
            model_name = self.current_model_name or "unknown.onnx"
            prov = self.provider_name

        if frame is None or sess is None:
            return {"status": "error", "class": "NOTHING", "confidence": 0.0, "latency_ms": 0.0}

        t0 = time.perf_counter()
        inp = self._preprocess(frame)
        logits = sess.run(None, {in_name: inp})[0][0] + LOGIT_BIAS
        e = np.exp(logits - np.max(logits))
        probs = e / np.sum(e)

        idx = int(np.argmax(probs))
        pred_cls = CLASSES[idx]
        conf = float(probs[idx])
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        final_cls = pred_cls if conf >= self.conf_threshold else "NOTHING"

        snap = frame.copy()
        h, w = snap.shape[:2]
        ch, cw = int(h * 0.75), int(w * 0.75)
        y1, x1 = (h - ch) // 2, (w - cw) // 2
        cv2.rectangle(snap, (x1, y1), (x1 + cw, y1 + ch), (0, 160, 255), 2)
        cv2.putText(snap, f"{final_cls} ({conf*100:.1f}%) [{latency_ms}ms]", (15, 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 180, 0), 2)
        ok_jpg, buf_jpg = cv2.imencode(".jpg", snap, [cv2.IMWRITE_JPEG_QUALITY, 85])

        ts_full = now_with_tz()
        p_pcts = [round(float(p) * 100.0, 2) for p in probs]

        with self.csv_lock:
            with open(INFER_CSV, "r", encoding="utf-8-sig") as f:
                stt = sum(1 for _ in f)
            img_name = f"{stt:03d}_{final_cls}_{conf*100:.0f}pct.jpg"
            cv2.imwrite(os.path.join(IMG_LOG_DIR, img_name), snap, [cv2.IMWRITE_JPEG_QUALITY, 85])

            with self.lock:
                lv_snap = self._format_levels_str()

            with open(INFER_CSV, "a", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow([
                    stt, ts_full, source, model_name, prov,
                    final_cls, round(conf * 100.0, 2),
                    p_pcts[0], p_pcts[1], p_pcts[2], p_pcts[3],
                    latency_ms, 0.0, lv_snap, img_name
                ])

        with self.lock:
            if ok_jpg:
                self.last_snap_jpg = buf_jpg.tobytes()
            self.last_class = final_cls
            self.last_label = CLASS_LABELS_VI[final_cls]
            self.last_conf = round(conf * 100.0, 1)
            self.last_probs = [round(float(p) * 100.0, 1) for p in probs]
            self.last_latency_ms = latency_ms
            self.system_state = f"Đã phân loại: {final_cls}"

            if source == "ESP32_SENSOR" and final_cls != "NOTHING":
                self.pending_cycle = {"t0": t_cycle_start, "row_idx": stt, "cls": final_cls}

            if final_cls in self.counts:
                self.counts[final_cls] += 1
            self.history.appendleft({
                "time": datetime.now().strftime("%H:%M:%S"),
                "label": CLASS_LABELS_VI[final_cls],
                "conf": round(conf * 100.0, 1),
                "source": source,
            })

        if final_cls == "NOTHING":
            self._log_table53(
                "Trạng thái khay rỗng",
                f"Kiểm tra ROI không có vật ({source})",
                f"NOTHING (conf={round(conf*100,1)}%, AI={latency_ms}ms)"
            )
        elif source == "ESP32_SENSOR":
            self._log_table53(
                "Kích hoạt phân loại tự động",
                f"Cảm biến HC-SR04 kích hoạt -> ROI 75% (ngưỡng >= {int(self.conf_threshold*100)}%)",
                f"{final_cls} (conf={round(conf*100,1)}%, AI={latency_ms}ms)"
            )

        detail = " | ".join(f"{c}:{p*100:.0f}%" for c, p in zip(CLASSES, probs))
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [{source}] -> {final_cls} ({detail}) [{latency_ms}ms]")

        return {
            "status": "ok",
            "class": final_cls,
            "confidence": round(conf * 100.0, 1),
            "latency_ms": latency_ms,
        }


server = SmartBinServer()


def gen_mjpeg():
    while True:
        with server.lock:
            frame = server.latest_frame.copy() if server.latest_frame is not None else None
        if frame is not None:
            h, w = frame.shape[:2]
            ch, cw = int(h * 0.75), int(w * 0.75)
            y1, x1 = (h - ch) // 2, (w - cw) // 2
            cv2.rectangle(frame, (x1, y1), (x1 + cw, y1 + ch), (0, 160, 255), 2)
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
        time.sleep(0.05)


@app.route("/capture", methods=["GET", "POST"])
@app.route("/predict", methods=["GET", "POST"])
@app.route("/classify", methods=["GET", "POST"])
@app.route("/api/capture", methods=["GET", "POST"])
@app.route("/api/predict", methods=["GET", "POST"])
@app.route("/api/classify", methods=["GET", "POST"])
def api_capture():
    src = request.args.get("source", "ESP32_SENSOR")
    return jsonify(server.capture_and_classify(source=src))


@app.route("/api/levels", methods=["GET", "POST"])
def api_levels():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        server.update_levels(data)
        return jsonify({"ok": True})
    with server.lock:
        return jsonify(server.levels)


@app.route("/")
def index():
    return render_template("index.html", models=server.available_models)


@app.route("/video_feed")
def video_feed():
    return Response(gen_mjpeg(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/last_capture.jpg")
def last_capture_jpg():
    with server.lock:
        jpg = server.last_snap_jpg
    if jpg is None:
        blank = np.full((360, 480, 3), 240, dtype=np.uint8)
        cv2.putText(blank, "CHO LENH TU ESP32...", (95, 185),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (100, 100, 100), 2)
        _, buf = cv2.imencode(".jpg", blank)
        jpg = buf.tobytes()
    return Response(jpg, mimetype="image/jpeg")


@app.route("/api/status")
def api_status():
    with server.lock:
        return jsonify({
            "model": server.current_model_name,
            "provider": server.provider_name,
            "camera_info": server.camera_info,
            "last_class": server.last_class,
            "last_label": server.last_label,
            "last_conf": server.last_conf,
            "last_probs": dict(zip(CLASSES, server.last_probs)),
            "last_latency_ms": server.last_latency_ms,
            "last_cycle_s": server.last_cycle_s,
            "system_state": server.system_state,
            "counts": server.counts,
            "levels": server.levels,
            "history": list(server.history),
        })


@app.route("/api/config", methods=["POST"])
def api_config():
    data = request.get_json(force=True)
    if "model" in data and data["model"] != server.current_model_name:
        server.load_model(data["model"])
    if "camera_mode" in data and data["camera_mode"] != server.camera_mode:
        server.camera_mode = data["camera_mode"]
        server._reopen_cam = True
    if "conf_threshold" in data:
        server.conf_threshold = max(0.3, min(0.99, float(data["conf_threshold"]) / 100.0))
        server.hw_specs = server._collect_and_save_specs()
    return jsonify({"ok": True})


@app.route("/api/manual_sort", methods=["POST"])
def api_manual_sort():
    t0 = time.perf_counter()
    cls = (request.get_json(force=True) or {}).get("class")
    if cls not in server.counts:
        return jsonify({"ok": False}), 400
    with server.lock:
        server.counts[cls] += 1
        server.history.appendleft({
            "time": datetime.now().strftime("%H:%M:%S"),
            "label": CLASS_LABELS_VI[cls],
            "conf": 100.0,
            "source": "THỦ CÔNG",
        })
    api_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    server._log_table53(
        "Điều khiển thủ công",
        f"Kích hoạt nút mở ngăn {cls} trên Web App",
        f"Phản hồi API: {api_ms} ms"
    )
    return jsonify({"ok": True})


@app.route("/api/reset", methods=["POST"])
def api_reset():
    t0 = time.perf_counter()
    with server.lock:
        for k in server.counts:
            server.counts[k] = 0
        server.history.clear()
        server.last_snap_jpg = None
        server.system_state = "Chờ tín hiệu cảm biến từ ESP32"
    api_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    server._log_table53(
        "Reset hệ thống",
        "Nhấn nút Reset bộ đếm & trạng thái trên Web App",
        f"Phản hồi API: {api_ms} ms"
    )
    return jsonify({"ok": True})


@app.route("/report")
def report_page():
    with server.csv_lock:
        infer_rows = list(csv.reader(open(INFER_CSV, encoding="utf-8-sig")))[1:] if os.path.exists(INFER_CSV) else []
        res_rows = list(csv.reader(open(RES_CSV, encoding="utf-8-sig")))[1:] if os.path.exists(RES_CSV) else []
        int_rows = list(csv.reader(open(INT_CSV, encoding="utf-8-sig")))[1:] if os.path.exists(INT_CSV) else []

    lats = [float(r[11]) for r in infer_rows if len(r) >= 13 and float(r[11]) > 0]
    cycs = [float(r[12]) for r in infer_rows if len(r) >= 13 and float(r[12]) > 0]
    rams = [float(r[2]) for r in res_rows if len(r) >= 6]
    cpus = [float(r[5]) for r in res_rows if len(r) >= 6]

    avg_lat = round(sum(lats) / len(lats), 2) if lats else 0.0
    min_lat = round(min(lats), 2) if lats else 0.0
    max_lat = round(max(lats), 2) if lats else 0.0
    fps = round(1000.0 / avg_lat, 2) if avg_lat > 0 else 0.0
    avg_cyc = round(sum(cycs) / len(cycs), 2) if cycs else 0.0
    avg_ram = round(sum(rams) / len(rams), 1) if rams else 0.0
    max_ram = round(max(rams), 1) if rams else 0.0
    avg_cpu = round(sum(cpus) / len(cpus), 1) if cpus else 0.0

    specs_html = "".join(f"<li><b>{k}:</b> {v}</li>" for k, v in server.hw_specs.items())
    t53_html = "".join(
        f"<tr><td>{r[0]}</td><td><b>{r[1]}</b></td><td>{r[2]}</td><td>{r[3]}</td><td style='color:#16a34a;font-weight:bold;'>{r[4]}</td></tr>"
        for r in int_rows[-20:]
    )

    return f"""
    <!DOCTYPE html>
    <html lang="vi"><head><meta charset="UTF-8"><title>Tổng Hợp Số Liệu Chương 5</title>
    <style>
      body{{font-family:Arial,sans-serif;max-width:1050px;margin:20px auto;padding:0 15px;color:#1e293b;}}
      h2{{color:#1d4ed8;border-bottom:2px solid #e2e8f0;padding-bottom:6px;}}
      table{{width:100%;border-collapse:collapse;margin-bottom:20px;font-size:13.5px;}}
      th,td{{border:1px solid #cbd5e1;padding:8px;text-align:left;}}
      th{{background:#f1f5f9;}}
    </style></head><body>
      <h2>1. Cấu hình phần cứng & Môi trường suy luận (Mục 5.3)</h2>
      <ul>{specs_html}</ul>

      <h2>2. Thống kê Độ trễ & Tài nguyên Jetson khi bật Web (Mục 5.3)</h2>
      <table>
        <tr><th>Chỉ số đo</th><th>Giá trị thực tế</th><th>Ghi chú</th></tr>
        <tr><td><b>AI Latency (trung bình / min / max)</b></td><td>{avg_lat} ms ({min_lat} – {max_lat} ms) | ~{fps} FPS</td><td>Tính trên {len(lats)} lượt suy luận</td></tr>
        <tr><td><b>Tổng thời gian chu trình (Cảm biến → Servo → LEVELS)</b></td><td><b>{avg_cyc} giây</b></td><td>Tính trên {len(cycs)} chu trình khép kín qua ESP32</td></tr>
        <tr><td><b>Bộ nhớ RAM sử dụng (Trung bình / Đỉnh)</b></td><td><b>{avg_ram} MB / {max_ram} MB</b> (Tổng {server.ram_total_mb} MB)</td><td>Đo khi chạy đồng thời Web GUI + ONNX ({len(rams)} mẫu)</td></tr>
        <tr><td><b>Mức tải CPU trung bình</b></td><td><b>{avg_cpu}%</b></td><td>Đo trực tiếp từ /proc/stat</td></tr>
      </table>

      <h2>3. Nhật ký kiểm thử tích hợp phần cứng & Web App (Bảng 5.3)</h2>
      <table>
        <tr><th>Thời gian (UTC+7)</th><th>Hạng mục</th><th>Cách đo</th><th>Giá trị ghi nhận</th><th>Kết quả</th></tr>
        {t53_html or "<tr><td colspan='5'>Chưa có lượt test nào — hãy thả rác qua cảm biến hoặc bấm Manual/Reset trên trang chủ.</td></tr>"}
      </table>
      <p><a href="/">← Quay lại Giao diện chính SmartBin</a></p>
    </body></html>
    """


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)