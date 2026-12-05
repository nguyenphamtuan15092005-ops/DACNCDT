#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(0x40);

// ================= 1. SƠ ĐỒ CHÂN GPIO =================
#define SDA_PIN 17
#define SCL_PIN 18

// Cảm biến cửa chụp (phát hiện tay / rác)
#define TRIG_CAP  5
#define ECHO_CAP  4

// 3 Cảm biến đo mức rác trong thùng
#define TRIG_BIN1 6   // Ngăn 1: PLASTIC
#define ECHO_BIN1 7

#define TRIG_BIN2 3   // Ngăn 2: PAPER_CARDBOARD
#define ECHO_BIN2 46

#define TRIG_BIN3 11  // Ngăn 3: METAL_GLASS / TRASH
#define ECHO_BIN3 12

// ================= 2. THÔNG SỐ SERVO ĐÃ TEST MƯỢT =================
#define SERVOMIN      170
#define SERVOMAX      530

#define SERVO_LEFT    1   // Kênh 1: Khay trái
#define SERVO_RIGHT   4   // Kênh 4: Khay phải
#define SERVO_ROUTER  15  // Kênh 15: Servo điều hướng 3 ngăn

// Góc khay đỡ an toàn tránh chạm biên cơ học
#define LEFT_CLOSE    5
#define LEFT_OPEN     90
#define RIGHT_CLOSE   170
#define RIGHT_OPEN    90

// Góc servo điều hướng 3 ngăn
#define ANGLE_BIN_1   30   // Ngăn 1 (Plastic)
#define ANGLE_BIN_2   90   // Ngăn 2 (Paper/Cardboard)
#define ANGLE_BIN_3   150  // Ngăn 3 (Metal/Glass/Trash)
#define ANGLE_REST    90   // Vị trí nghỉ giữa

// ================= 3. NGƯỠNG CẢM BIẾN & THỜI GIAN =================
#define CAPTURE_TRIGGER_CM  10.0  // Kích hoạt khi có vật < 10cm
#define CAPTURE_RESET_CM    12.5  // Mở lại cảm biến khi khay trống (>= 12.5cm)
#define HAND_DELAY_MS       2000  // Đợi 2 giây rút tay ra
#define DROP_WAIT_MS        3000  // Mở khay chờ 3 giây cho rác rơi hẳn

#define BIN_EMPTY_CM        38.0  // Khoảng cách từ cảm biến tới đáy thùng = 38cm (0%)
#define BIN_FULL_CM         20.0  // Khoảng cách báo đầy = 20cm (rác cao 18cm, chừa 2cm mép thùng = 100%)

int angleToPulse(int angle) {
  return map(constrain(angle, 0, 180), 0, 180, SERVOMIN, SERVOMAX);
}

// Đo 9 lần, bỏ xung mồi, lọc nhiễu dội tường (> 42cm) và lấy giá trị trung vị
float getDistance(int trigPin, int echoPin) {
  float samples[9];
  int valid = 0;

  // Bỏ 1 xung mồi đầu tiên để ổn định đầu dò HC-SR04
  digitalWrite(trigPin, LOW);
  delayMicroseconds(5);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);
  pulseIn(echoPin, HIGH, 20000);
  delay(30);

  for (int i = 0; i < 9; i++) {
    digitalWrite(trigPin, LOW);
    delayMicroseconds(2);
    digitalWrite(trigPin, HIGH);
    delayMicroseconds(10);
    digitalWrite(trigPin, LOW);

    long duration = pulseIn(echoPin, HIGH, 25000);
    if (duration > 0) {
      float d = (duration * 0.0343) / 2.0;
      if (d >= 2.0 && d <= 42.0) {
        samples[valid++] = d;
      }
    }
    delay(25);
  }

  if (valid == 0) return -1.0;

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

// Đo mức đầy 3 ngăn cách nhau 100ms chống nhiễu chéo và gửi lên bridge_pc.py -> app.py
void sendLevelsOnce() {
  float d1 = getDistance(TRIG_BIN1, ECHO_BIN1);
  delay(100);
  float d2 = getDistance(TRIG_BIN2, ECHO_BIN2);
  delay(100);
  float d3 = getDistance(TRIG_BIN3, ECHO_BIN3);

  float safeD1 = (d1 < 0.0 || d1 > BIN_EMPTY_CM) ? BIN_EMPTY_CM : d1;
  float safeD2 = (d2 < 0.0 || d2 > BIN_EMPTY_CM) ? BIN_EMPTY_CM : d2;
  float safeD3 = (d3 < 0.0 || d3 > BIN_EMPTY_CM) ? BIN_EMPTY_CM : d3;

  int f1 = (safeD1 <= BIN_FULL_CM) ? 1 : 0;
  int f2 = (safeD2 <= BIN_FULL_CM) ? 1 : 0;
  int f3 = (safeD3 <= BIN_FULL_CM) ? 1 : 0;

  Serial.print("LEVELS:");
  Serial.print(f1); Serial.print(","); Serial.print(safeD1, 1); Serial.print(",");
  Serial.print(f2); Serial.print(","); Serial.print(safeD2, 1); Serial.print(",");
  Serial.print(f3); Serial.print(","); Serial.println(safeD3, 1);
}

// Chu trình quay điều hướng -> mở khay 3s -> đóng khay -> về góc nghỉ -> báo mức đầy mới
void sortTrash(int binNum, int routerAngle, String label) {
  pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(routerAngle));
  delay(600);

  pwm.setPWM(SERVO_LEFT,  0, angleToPulse(LEFT_OPEN));
  delay(100);
  pwm.setPWM(SERVO_RIGHT, 0, angleToPulse(RIGHT_OPEN));
  delay(DROP_WAIT_MS);

  pwm.setPWM(SERVO_LEFT,  0, angleToPulse(LEFT_CLOSE));
  delay(100);
  pwm.setPWM(SERVO_RIGHT, 0, angleToPulse(RIGHT_CLOSE));
  delay(500);

  pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(ANGLE_REST));
  delay(500);

  Serial.print("ACK:SORTED:"); Serial.print(binNum);
  Serial.print(":"); Serial.println(label);

  sendLevelsOnce();
}

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);

  pwm.begin();
  pwm.setOscillatorFrequency(27000000);
  pwm.setPWMFreq(50);

  pinMode(TRIG_CAP, OUTPUT);  pinMode(ECHO_CAP, INPUT);
  pinMode(TRIG_BIN1, OUTPUT); pinMode(ECHO_BIN1, INPUT);
  pinMode(TRIG_BIN2, OUTPUT); pinMode(ECHO_BIN2, INPUT_PULLDOWN);
  pinMode(TRIG_BIN3, OUTPUT); pinMode(ECHO_BIN3, INPUT);

  digitalWrite(TRIG_CAP, LOW);
  digitalWrite(TRIG_BIN1, LOW);
  digitalWrite(TRIG_BIN2, LOW);
  digitalWrite(TRIG_BIN3, LOW);

  pwm.setPWM(SERVO_LEFT,   0, angleToPulse(LEFT_CLOSE));
  delay(150);
  pwm.setPWM(SERVO_RIGHT,  0, angleToPulse(RIGHT_CLOSE));
  delay(150);
  pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(ANGLE_REST));

  delay(1000);
  Serial.println("ESP32_READY");
  sendLevelsOnce();
  Serial.println("STATUS:READY");
}

void loop() {
  if (Serial.available() > 0) {
    String req = Serial.readStringUntil('\n');
    req.trim();
    if (req == "GET_LEVELS") {
      sendLevelsOnce();
    }
  }

  float dist = getDistance(TRIG_CAP, ECHO_CAP);
  if (dist > 0 && dist < CAPTURE_TRIGGER_CM) {
    Serial.println("STATUS:HAND_DETECTED");
    delay(HAND_DELAY_MS);

    while (Serial.available() > 0) Serial.read();

    Serial.println("CMD:CAPTURE");

    String receivedCmd = "";
    unsigned long waitStart = millis();
    while (millis() - waitStart < 10000) {
      if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();
        if (line.startsWith("BIN:")) {
          receivedCmd = line;
          break;
        }
      }
      delay(10);
    }

    if (receivedCmd.startsWith("BIN:")) {
      String cls = receivedCmd.substring(4);
      if (cls == "PLASTIC") {
        sortTrash(1, ANGLE_BIN_1, cls);
      } else if (cls == "PAPER_CARDBOARD") {
        sortTrash(2, ANGLE_BIN_2, cls);
      } else if (cls == "METAL_GLASS" || cls == "TRASH") {
        sortTrash(3, ANGLE_BIN_3, cls);
      }
    }

    while (true) {
      float checkDist = getDistance(TRIG_CAP, ECHO_CAP);
      if (checkDist < 0 || checkDist >= CAPTURE_RESET_CM) {
        break;
      }
      delay(100);
    }
    delay(300);
    Serial.println("STATUS:READY");
  }

  delay(50);
}