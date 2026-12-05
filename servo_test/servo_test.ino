#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(0x40);

#define SDA_PIN 4
#define SCL_PIN 5

#define SERVOMIN      170
#define SERVOMAX      530

#define SERVO_LEFT    1   // Khay trái
#define SERVO_RIGHT   4   // Khay phải
#define SERVO_ROUTER  15  // Servo điều hướng 3 ngăn rẻ quạt

#define LEFT_CLOSE    30
#define LEFT_OPEN     90
#define RIGHT_CLOSE   150
#define RIGHT_OPEN    90

// 3 góc ngăn hình rẻ quạt
#define ANGLE_BIN_1   5    // Ngăn 1: Nhựa (Góc trái)
#define ANGLE_BIN_2   90   // Ngăn 2: Giấy (Chính giữa - Home)
#define ANGLE_BIN_3   175  // Ngăn 3: Kim loại (Góc phải)

int curLeft   = LEFT_CLOSE;
int curRight  = RIGHT_CLOSE;
int curRouter = ANGLE_BIN_2;

int angleToPulse(int angle) {
  return map(constrain(angle, 0, 180), 0, 180, SERVOMIN, SERVOMAX);
}

// Hàm quay 1 servo từ từ từng độ một (stepDelayMs càng lớn quay càng chậm)
void moveSmooth(int channel, int &currentAngle, int targetAngle, int stepDelayMs) {
  if (currentAngle == targetAngle) return;
  int step = (targetAngle > currentAngle) ? 1 : -1;
  while (currentAngle != targetAngle) {
    currentAngle += step;
    pwm.setPWM(channel, 0, angleToPulse(currentAngle));
    delay(stepDelayMs);
  }
}

// Hàm mở hoặc đóng cả 2 cánh cửa thật chậm cùng lúc
void moveDoorsSmooth(int targetLeft, int targetRight, int stepDelayMs) {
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

void testBinCycle(const char* binName, int routerAngle) {
  Serial.print("=== BAT DAU TEST: "); Serial.print(binName);
  Serial.print(" (Goc: "); Serial.print(routerAngle); Serial.println(") ===");

  // 1. Quay máng điều hướng từ từ tới ngăn đích
  Serial.println("  [1] Dang xoay mang dinh huong...");
  moveSmooth(SERVO_ROUTER, curRouter, routerAngle, 20);
  delay(2000); // Nghỉ 2 giây sau khi xoay xong

  // 2. Mở 2 cánh cửa thật chậm (25ms / 1 độ -> mất ~1.5 giây để mở hết)
  Serial.println("  [2] Dang mo cua tu tu...");
  moveDoorsSmooth(LEFT_OPEN, RIGHT_OPEN, 25);
  delay(4000); // Giữ cửa mở 4 giây để quan sát

  // 3. Đóng 2 cánh cửa thật chậm
  Serial.println("  [3] Dang dong cua tu tu...");
  moveDoorsSmooth(LEFT_CLOSE, RIGHT_CLOSE, 25);
  delay(2000); // Nghỉ 2 giây sau khi đóng khít

  // 4. Trả máng điều hướng từ từ về Home (90°)
  Serial.println("  [4] Tra mang ve vi tri Home (90 deg)...");
  moveSmooth(SERVO_ROUTER, curRouter, ANGLE_BIN_2, 20);
  delay(3000); // Nghỉ 3 giây trước khi sang ngăn tiếp theo
}

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);

  pwm.begin();
  pwm.setOscillatorFrequency(27000000);
  pwm.setPWMFreq(50);
  delay(300);

  // Đưa về vị trí đóng cửa & Home ngay khi bật nguồn
  pwm.setPWM(SERVO_LEFT,   0, angleToPulse(LEFT_CLOSE));
  delay(200);
  pwm.setPWM(SERVO_RIGHT,  0, angleToPulse(RIGHT_CLOSE));
  delay(200);
  pwm.setPWM(SERVO_ROUTER, 0, angleToPulse(ANGLE_BIN_2));

  delay(2000);
  Serial.println("=== TEST CO KHI CHAM (QUAN SAT TUNG BUOC) ===");
}

void loop() {
  testBinCycle("NGAN 1 - NHUA", ANGLE_BIN_1);
  testBinCycle("NGAN 2 - GIAY", ANGLE_BIN_2);
  testBinCycle("NGAN 3 - KIM LOAI", ANGLE_BIN_3);

  Serial.println("--- Nghi 5 giay truoc chu ky moi ---\n");
  delay(5000);
}