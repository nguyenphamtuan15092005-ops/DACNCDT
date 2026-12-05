#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(0x40);

// ================= 1. SƠ ĐỒ CHÂN GPIO =================
#define SDA_PIN 4
#define SCL_PIN 5

// 3 Cảm biến siêu âm đặt nằm ngang ở mức báo đầy
#define TRIG_BIN1 14  // Ngăn 1: Nhựa (PLASTIC)
#define ECHO_BIN1 13

#define TRIG_BIN2 11  // Ngăn 2: Giấy (PAPER_CARDBOARD)
#define ECHO_BIN2 10

#define TRIG_BIN3 3   // Ngăn 3: Kim loại (METAL_GLASS)
#define ECHO_BIN3 46

// ================= 2. THÔNG SỐ SERVO ĐÃ ĐẢO ĐÚNG CHIỀU ĐÓNG/MỞ =================
#define SERVOMIN      170
#define SERVOMAX      530

#define SERVO_LEFT    1   // Kênh 1: Khay trái
#define SERVO_RIGHT   4   // Kênh 4: Khay phải
#define SERVO_ROUTER  15  // Kênh 15: Servo điều hướng 3 ngăn rẻ quạt

// Đã đảo ngược chiều đóng <-> mở cho khớp cơ khí thực tế
#define LEFT_CLOSE    90   // Khay trái ĐÓNG
#define LEFT_OPEN     30   // Khay trái MỞ
#define RIGHT_CLOSE   90   // Khay phải ĐÓNG
#define RIGHT_OPEN    150  // Khay phải MỞ

// 3 góc ngăn hình rẻ quạt (Home luôn là Ngăn 2 - Giấy 90°)
#define ANGLE_BIN_1   5    // Ngăn 1 (Góc trái 5°): Nhựa (PLASTIC)
#define ANGLE_BIN_2   90   // Ngăn 2 (Chính giữa 90° - HOME): Giấy (PAPER_CARDBOARD)
#define ANGLE_BIN_3   175  // Ngăn 3 (Góc phải 175°): Kim loại / Thủy tinh (METAL_GLASS)
#define ANGLE_HOME    90   // Vị trí nghỉ mặc định luôn là Ngăn Giấy

// ================= 3. NGƯỠNG CẢM BIẾN NGANG & THỜI GIAN =================
#define DROP_WAIT_MS  3000  // Mở cửa chờ 3 giây cho rác rơi hẳn
#define BIN_FULL_CM   15.0  // Khoảng cách <= 15cm (rác chắn ngang tia cảm biến) -> Báo đầy (1)
#define BIN_MAX_CM    38.0  // Khoảng cách tối đa lòng ngăn khi trống (0%)

int curLeft   = LEFT_CLOSE;
int curRight  = RIGHT_CLOSE;
int curRouter = ANGLE_HOME;

int angleToPulse(int angle) {
  return map(constrain(angle, 0, 180), 0, 180, SERVOMIN, SERVOMAX);
}

// Quay máng điều hướng êm ái từng độ một tránh sụt áp
void moveRouterSmooth(int targetAngle, int stepDelayMs = 12) {
  if (curRouter == targetAngle) return;
  int step = (targetAngle > curRouter) ? 1 : -1;
  while (curRouter != targetAngle) {
    curRouter += step;
    pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(curRouter));
    delay(stepDelayMs);
  }
}

// Đóng hoặc mở 2 cánh cửa đồng bộ êm ái từng độ một
void moveDoorsSmooth(int targetLeft, int targetRight, int stepDelayMs = 15) {
  while (curLeft != targetLeft || curRight != targetRight) {
    if (curLeft != targetLeft) {
      curLeft += (targetLeft > curLeft) ? 1 : -1;
      pwm.setPWM(SERVO_LEFT, 0, angleToPulse(curLeft));
    }
    if (curRight != targetRight) {
      curRight += (targetRight > curRight) ? 1 : -1;
      pwm.setPWM(SERVO_RIGHT, 0, angleToPulse(curRight));
    }
    delay(stepDelayMs);
  }
}

// Ép đóng chặt 2 cánh cửa và đưa máng về Home (90°) ngay khi cấp nguồn
void resetAllToHomeAndClose() {
  for (int i = 0; i < 4; i++) {
    pwm.setPWM(SERVO_LEFT,   0, angleToPulse(LEFT_CLOSE));
    delay(60);
    pwm.setPWM(SERVO_RIGHT,  0, angleToPulse(RIGHT_CLOSE));
    delay(60);
    pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(ANGLE_HOME));
    delay(80);
  }
  curLeft   = LEFT_CLOSE;
  curRight  = RIGHT_CLOSE;
  curRouter = ANGLE_HOME;
}

// Đo 9 mẫu trung vị, bỏ xung mồi đầu tiên để chống nhiễu
float getDistance(int trigPin, int echoPin) {
  float samples[9];
  int valid = 0;

  digitalWrite(trigPin, LOW);
  delayMicroseconds(5);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);
  pulseIn(echoPin, HIGH, 20000);
  delay(25);

  for (int i = 0; i < 9; i++) {
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);
    digitalWrite(trigPin, LOW);

    long duration = pulseIn(echoPin, HIGH, 25000);
    if (duration > 0) {
      float d = (duration * 0.0343) / 2.0;
      if (d >= 2.0 && d <= 45.0) {
        samples[valid++] = d;
      }
    }
    delay(20);
  }

  if (valid == 0) return BIN_MAX_CM;

  for (int i = 0; i < valid - 1; i++) {
    for (int j = i + 1; j < valid; j++) {
      if (samples[i] > samples[j]) {
        float tmp = samples[i];
        samples[i] = samples[j];
        samples[j] = tmp;
      }
    }
  }
  return samples[valid / 2];
}

// Đo 3 cảm biến đặt ngang và gửi trạng thái đầy lên bridge_pc.py -> Jetson Nano
void sendLevelsOnce() {
  float d1 = getDistance(TRIG_BIN1, ECHO_BIN1);
  delay(80);
  float d2 = getDistance(TRIG_BIN2, ECHO_BIN2);
  delay(80);
  float d3 = getDistance(TRIG_BIN3, ECHO_BIN3);

  float safeD1 = (d1 > BIN_MAX_CM) ? BIN_MAX_CM : d1;
  float safeD2 = (d2 > BIN_MAX_CM) ? BIN_MAX_CM : d2;
  float safeD3 = (d3 > BIN_MAX_CM) ? BIN_MAX_CM : d3;

  int f1 = (safeD1 <= BIN_FULL_CM) ? 1 : 0;
  int f2 = (safeD2 <= BIN_FULL_CM) ? 1 : 0;
  int f3 = (safeD3 <= BIN_FULL_CM) ? 1 : 0;

  Serial.print("LEVELS:");
  Serial.print(f1); Serial.print(","); Serial.print(safeD1, 1); Serial.print(",");
  Serial.print(f2); Serial.print(","); Serial.print(safeD2, 1); Serial.print(",");
  Serial.print(f3); Serial.print(","); Serial.println(safeD3, 1);
}

// Trình tự phân loại chuẩn:
// 1. Xoay servo định hướng Kênh 15 tới đúng ngăn trước
// 2. Mở 2 cánh cửa (30° và 150°) xả rác xuống
// 3. Đóng 2 cánh cửa về vị trí ngang (90° và 90°)
// 4. Trả servo định hướng về Home (90° - Ngăn Giấy)
void sortTrash(int binNum, int routerAngle, String label) {
  // Bước 1: Xoay servo điều hướng Kênh 15 tới ngăn đích trước
  moveRouterSmooth(routerAngle, 12);
  delay(400);

  // Bước 2: Mở 2 cánh cửa để xả rác
  moveDoorsSmooth(LEFT_OPEN, RIGHT_OPEN, 15);
  delay(DROP_WAIT_MS);

  // Bước 3: Đóng chặt 2 cánh cửa lại
  moveDoorsSmooth(LEFT_CLOSE, RIGHT_CLOSE, 15);
  delay(400);

  // Bước 4: Trả servo điều hướng về vị trí Home (90° - Ngăn Giấy)
  moveRouterSmooth(ANGLE_HOME, 12);
  delay(400);

  Serial.print("ACK:SORTED:"); Serial.print(binNum);
  Serial.print(":"); Serial.println(label);

  // Bước 5: Đo lại cảm biến ngang 3 ngăn và báo sẵn sàng lượt kế tiếp
  sendLevelsOnce();
  Serial.println("STATUS:READY");
}

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);

  pwm.begin();
  pwm.setOscillatorFrequency(27000000);
  pwm.setPWMFreq(50);
  delay(250);

  // VỪA CẤP NGUỒN: Đóng chặt 2 nắp (90°) và đưa máng về Home (90° - Ngăn Giấy)
  resetAllToHomeAndClose();

  pinMode(TRIG_BIN1, OUTPUT); pinMode(ECHO_BIN1, INPUT);
  pinMode(TRIG_BIN2, OUTPUT); pinMode(ECHO_BIN2, INPUT);
  pinMode(TRIG_BIN3, OUTPUT); pinMode(ECHO_BIN3, INPUT_PULLDOWN);

  digitalWrite(TRIG_BIN1, LOW);
  digitalWrite(TRIG_BIN2, LOW);
  digitalWrite(TRIG_BIN3, LOW);

  while (Serial.available() > 0) Serial.read();

  delay(400);
  Serial.println("ESP32_READY");
  sendLevelsOnce();
  Serial.println("STATUS:READY");
}

void loop() {
  if (Serial.available() > 0) {
    String line = Serial.readStringUntil('\n');
    line.trim();

    if (line == "GET_LEVELS") {
      sendLevelsOnce();
    } 
    else if (line == "RESET_HOME") {
      resetAllToHomeAndClose();
      Serial.println("STATUS:READY");
    }
    else if (line.startsWith("BIN:")) {
      String cls = line.substring(4);
      if (cls == "PLASTIC") {
        sortTrash(1, ANGLE_BIN_1, cls);          // Ngăn 1 (5°): Nhựa
      } else if (cls == "PAPER_CARDBOARD") {
        sortTrash(2, ANGLE_BIN_2, cls);          // Ngăn 2 (90° - Home): Giấy
      } else if (cls == "METAL_GLASS" || cls == "TRASH") {
        sortTrash(3, ANGLE_BIN_3, cls);          // Ngăn 3 (175°): Kim loại / Thủy tinh
      }
      // Xóa sạch bộ đệm Serial để không nhận trùng lệnh cũ lúc cửa đang mở
      while (Serial.available() > 0) Serial.read();
    }
  }
  delay(20);
}