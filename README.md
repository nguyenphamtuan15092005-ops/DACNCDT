Hello! It's me, K68M-MT1
Welcome to my project !!!


Dataset: https://drive.google.com/file/d/1849rvuimSTtpAFbcTa7WeflSmm5H0ZEm/view?usp=sharing

My models: https://drive.google.com/file/d/1lPa_vXNIjnXWm2nNDIdOyx1j1PK2msHp/view?usp=drive_link

1. TONG QUAN & KIEN TRUC HE THONG

He thong ung dung Thi giac may tinh tai bien (NVIDIA Jetson Nano) ket hop vi dieu
khien ESP32-S3 va mach dieu khien xung PCA9685 de phan loai tu dong 3 nhom rac
tai che (Nhua, Giay/Bia, Kim loai/Thuy tinh) theo thoi gian thuc, dong thoi giam
sat muc day va thong ke tren Web Dashboard.

Luong du lieu 3 lop:

[Camera CSI IMX219] -> [Jetson Nano: ONNX + Flask Web] <--(HTTP/LAN)--> [PC Bridge] <--(UART 115200)--> [ESP32-S3 + PCA9685]

- Jetson Nano (app_c.py): Nhan dien Real-time (ROI 75%, loc on dinh 3 frame,
  hieu chinh LOGIT_BIAS chong nham nen trong) va chay Web Dashboard.
- PC Bridge (bridge_pc.py): Dong bo hai chieu HTTP JSON <-> UART (do tre LAN
  40-65ms), khoa quet AI khi cua dang mo xa rac.
- ESP32-S3 (logic1.ino): Dieu khien 3 Servo muot tung do mot chong sut ap va
  doc 3 cam bien sieu am HC-SR04 lap ngang (loc trung vi 9 mau).

2. SO DO DAU NOI PHAN CUNG (PINOUT)

   
- PCA9685 (Dia chi 0x40): SDA = GPIO 4 | SCL = GPIO 5 | Nguon rieng 5V-3A
- Servo Cua trai (Kenh 1 PCA9685): Dong = 90 do | Mo = 30 do
- Servo Cua phai (Kenh 4 PCA9685): Dong = 90 do | Mo = 150 do
- Servo Dieu huong (Kenh 14 PCA9685): Nhua = 5 do | Giay (Home) = 90 do | Kim loai = 175 do
- HC-SR04 Ngan 1 (Nhua): TRIG 14 / ECHO 13 (Lap ngang, nguong day <= 1.5 cm)
- HC-SR04 Ngan 2 (Giay): TRIG 11 / ECHO 10 (Lap ngang, nguong day <= 5.0 cm)
- HC-SR04 Ngan 3 (Kim loai): TRIG 3 / ECHO 46 (Lap ngang, nguong day <= 5.0 cm)

3. CAU TRUC THU MUC & KHOI CHAY


AIoT-SmartBin/
  |- firmware_esp32/logic1.ino   (Nap qua Arduino IDE cho ESP32-S3)
  |- pc_bridge/bridge_pc.py      (Chay: python bridge_pc.py)
  |- jetson_ai/app_c.py          (Chay: python3 app_c.py -> Web port 5000)




TIEN DO THUC HIEN CONG VIEC (14 TUAN)

- Tuan 1: Khao sat bai toan, thiet ke kien truc Edge AI phan tan va ban ve co
          khi thung 3 ngan hinh re quat.
- Tuan 2: Thu thap du lieu 4 lop, huan luyen va xuat mo hinh phan loai ONNX.
- Tuan 3: Gia cong khung thung, lap dat 3 Servo, 3 cam bien HC-SR04 nam ngang
          va tach nguon 5V.
- Tuan 4: Lap trinh firmware ESP32-S3 (logic1.ino) dieu khien Servo quay muot
          va loc trung vi 9 mau cho cam bien sieu am.
- Tuan 5-6: Xay dung Web Dashboard hien thi video truc tiep, lich su phan loai,
          thong ke va canh bao muc day 3 ngan.
- Tuan 7: Lap trinh cau noi bridge_pc.py dong bo HTTP <-> UART va tich hop
          khep kin toan bo he thong.
- Tuan 8: Hieu chinh goc mo cua, nguong cam bien ngang rieng tung ngan va
          LOGIT_BIAS -> Hoan tat 100% ky thuat.
- Tuan 9: Chay kiem thu thuc te, tinh chinh nho cac loi vat co khi/dien va thu
          thap bang so lieu thuc nghiem.
- Tuan 10: Tong hop tai lieu, day ma nguon len GitHub va hoan thien quyen bao
           cao do an
- Tuan 14: Trien khai suy luan Real-time (app_c.py) tren Jetson Nano voi ROI 75%
          va bo loc xac nhan 3 frame lien tiep. Bo qua cam bien Hand_detect
