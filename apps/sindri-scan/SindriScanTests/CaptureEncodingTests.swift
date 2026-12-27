import XCTest
import simd
@testable import SindriScan

final class CaptureEncodingTests: XCTestCase {
    func testManifestUsesImmutableFileRecords() throws {
        let manifest = ScanManifest(schemaVersion: 1, captureId: "00000000-0000-0000-0000-000000000001", createdAt: Date(timeIntervalSince1970: 0), device: .init(model: "iPad", systemName: "iPadOS", systemVersion: "17.0", lidar: true, sceneDepth: true, meshWithClassification: true), coordinateSystem: "arkit-right-handed-y-up-meters", streams: .init(video: "video.hevc.mov", frames: "frames.jsonl"), mesh: .init(anchors: "mesh.ply", planes: "planes.json"), automaticDimensions: nil, referenceMeasurements: [], files: [.init(path: "video.hevc.mov", bytes: 3, sha256: String(repeating: "a", count: 64), mediaType: "video/quicktime")])
        let data = try JSONEncoder.sindri.encode(manifest)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["schemaVersion"] as? Int, 1)
        XCTAssertEqual(object["coordinateSystem"] as? String, "arkit-right-handed-y-up-meters")
    }

    func testColumnMajorPoseEncoding() {
        var matrix = matrix_identity_float4x4; matrix.columns.3 = SIMD4(1, 2, 3, 1)
        XCTAssertEqual(Array(columnMajor(matrix).suffix(4)), [1, 2, 3, 1])
    }

    func testTenHertzCadenceFromThirtyHertzRecordedTimestamps() {
        var cadence = CaptureCadence(framesPerSecond: 10)
        let accepted = (0..<31).map { Double($0) / 30 }.filter { cadence.accepts($0) }
        XCTAssertEqual(accepted.count, 11)
        XCTAssertEqual(accepted.last!, 1, accuracy: 0.0001)
    }

    func testFloat16DepthEncodingIsLittleEndianAndRoundTrips() {
        let source: [Float] = [0.25, 1, 4.5]
        let data = encodeFloat16LittleEndian(source)
        XCTAssertEqual(data.count, 6)
        let decoded = data.withUnsafeBytes { bytes in (0..<3).map { index in Float(Float16(bitPattern: UInt16(littleEndian: bytes.loadUnaligned(fromByteOffset: index * 2, as: UInt16.self)))) } }
        XCTAssertEqual(decoded, source)
    }

    func testHashingDetectsChangedManifestEvidence() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: url) }
        try Data("first".utf8).write(to: url); let first = try Hashing.sha256(url)
        try Data("second".utf8).write(to: url); XCTAssertNotEqual(first, try Hashing.sha256(url))
    }

    func testHealthPolicyRecoversAfterDiskTrackingAndInterruptionWarnings() {
        XCTAssertEqual(CaptureHealth.evaluate(availableBytes: 100, trackingNormal: true, interrupted: false), .lowStorage)
        XCTAssertEqual(CaptureHealth.evaluate(availableBytes: 1_000_000_000, trackingNormal: false, interrupted: false), .trackingLimited)
        XCTAssertEqual(CaptureHealth.evaluate(availableBytes: 1_000_000_000, trackingNormal: true, interrupted: true), .interrupted)
        XCTAssertEqual(CaptureHealth.evaluate(availableBytes: 1_000_000_000, trackingNormal: true, interrupted: false), .ready)
    }

    func testCoarseWallDimensionsIgnoreSparseEdgeOutliers() throws {
        var points: [SIMD3<Float>] = []
        for x in 0...20 { for z in 0...10 { for y in 0...10 {
            points.append(SIMD3(Float(x) * 0.1, Float(y) * 0.25, Float(z) * 0.1))
        }}}
        points.append(SIMD3(20, 20, 20))
        let dimensions = try XCTUnwrap(DimensionEstimator.estimate(points: points, horizontalAxis: SIMD3(1, 0, 0), floorY: 0, planeCount: 3))
        XCTAssertEqual(dimensions.lengthMm, 2000, accuracy: 100)
        XCTAssertEqual(dimensions.widthMm, 1000, accuracy: 100)
        XCTAssertEqual(dimensions.heightMm, 2500, accuracy: 100)
    }
}
