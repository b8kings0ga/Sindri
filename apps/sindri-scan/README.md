# Sindri Scan

Native iPadOS 17 LiDAR evidence capture for Sindri. It uses one ARKit session
and does not use RoomPlan. The app writes an immutable `.sindriscan` package,
uploads it with the one-time pairing protocol, or shares the package through
Files/AirDrop.

The default UI is a direct wall-scanner mode: the live camera opens immediately,
one record control starts/stops capture, and a decimated wall mesh provides fast
length/width/height estimates. The immutable package still keeps full-resolution
depth and final mesh evidence for reconstruction on the Mac.

## Run on a personal iPad

1. Open `SindriScan.xcodeproj` in Xcode 16 or newer.
2. Select the `SindriScan` target, Signing & Capabilities, and choose your free
   Personal Team. Change the bundle identifier if Xcode reports a collision.
3. Connect the LiDAR iPad, trust the Mac, select it as the run destination and
   press Run. A paid Developer Program membership is not required for local
   development installation, but free provisioning expires periodically.
4. In the Sindri Viewer choose **现场空间 → 配对新扫描**, then scan its QR code.

The simulator build is useful for compile checks only. Capture deliberately
refuses to start without scene depth and mesh classification.
