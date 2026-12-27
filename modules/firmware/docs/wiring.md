# ESP32-S3 digital HIL wiring contract

Do not wire the boards until the SuperMini `INFO_UF2.TXT`, front/back photos,
silkscreen and usable pins have produced an exact central board Asset. A bare
nRF52840 or Feather Asset is not a substitute. Power each board from its own
data-capable USB cable. Join GND only; never join 5V, RAW, VCC or battery pins.

| Test | ESP32-S3 | Fixture logical signal | Protection |
| --- | --- | --- | --- |
| GPIO output | GPIO4 -> | FT_DIN0 | 1 kOhm series |
| GPIO input | GPIO5 <- | FT_DOUT0 | 1 kOhm series |
| PWM measure | GPIO6 -> | FT_PWM_IN | 1 kOhm series |
| ADC stimulus | GPIO7 <- | FT_PWM_DAC | 10 kOhm series; 1 uF GPIO7-to-GND |
| I2C SDA | GPIO8 <-> | FT_I2C_SDA | 330 Ohm series |
| I2C SCL | GPIO9 <-> | FT_I2C_SCL | 330 Ohm series |
| SPI CS | GPIO10 <-> | FT_SPI_CS | 330 Ohm series |
| SPI MOSI | GPIO11 -> | FT_SPI_MISO | 330 Ohm series |
| SPI SCK | GPIO12 -> | FT_SPI_SCK | 330 Ohm series |
| SPI MISO | GPIO13 <- | FT_SPI_MOSI | 330 Ohm series |

Use one pair of 4.7 kOhm I2C pull-ups to fixture 3.3 V. Do not connect ESP32 EN
or BOOT in this revision. Automatic power control, current measurement and
download-mode control require locked INA219/eFuse/2N7002 Assets in a later stage.
