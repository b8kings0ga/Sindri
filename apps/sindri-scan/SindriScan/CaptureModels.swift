import Foundation
import simd

enum LiveViewStyle: String, CaseIterable, Identifiable {
    case composite
    case model
    var id: String { rawValue }
    var title: String { self == .composite ? "实景" : "3D 模型" }
}

struct PairingPayload: Codable {
    let schemaVersion: Int
    let endpoint: URL
    let project: String
    let token: String
    let expiresAt: Date
}

struct CaptureFile: Codable, Hashable {
    let path: String
    let bytes: Int64
    let sha256: String
    let mediaType: String
}

struct ScanManifest: Codable {
    struct Device: Codable {
        let model: String
        let systemName: String
        let systemVersion: String
        let lidar: Bool
        let sceneDepth: Bool
        let meshWithClassification: Bool
    }
    struct Streams: Codable { let video: String; let frames: String }
    struct Mesh: Codable { let anchors: String; let planes: String }
    let schemaVersion: Int
    let captureId: String
    let createdAt: Date
    let device: Device
    let coordinateSystem: String
    let streams: Streams
    let mesh: Mesh
    let automaticDimensions: AutomaticDimensions?
    let referenceMeasurements: [ReferenceMeasurement]
    let files: [CaptureFile]
}

struct AutomaticDimensions: Codable, Equatable {
    let lengthMm: Int
    let widthMm: Int
    let heightMm: Int
    let confidence: Double
    let source: String
}

enum DimensionEstimator {
    static func estimate(points: [SIMD3<Float>], horizontalAxis: SIMD3<Float>?, floorY: Float?, planeCount: Int) -> AutomaticDimensions? {
        guard points.count >= 24 else { return nil }
        let up = SIMD3<Float>(0, 1, 0)
        var first = horizontalAxis ?? SIMD3<Float>(1, 0, 0)
        first.y = 0
        guard simd_length_squared(first) > 0.01 else { return nil }
        first = simd_normalize(first)
        let second = simd_normalize(simd_cross(up, first))
        let firstValues = points.map { simd_dot($0, first) }.sorted()
        let secondValues = points.map { simd_dot($0, second) }.sorted()
        let yValues = points.map(\.y).sorted()
        let low = max(0, Int(Double(points.count - 1) * 0.01))
        let high = min(points.count - 1, Int(Double(points.count - 1) * 0.99))
        let spanA = max(0, firstValues[high] - firstValues[low])
        let spanB = max(0, secondValues[high] - secondValues[low])
        let baseY = floorY ?? yValues[low]
        let height = max(0, yValues[high] - baseY)
        guard max(spanA, spanB) > 0.2, height > 0.2 else { return nil }
        let pointScore = min(1, Double(points.count) / 1_500)
        let planeScore = min(1, Double(planeCount) / 3)
        return AutomaticDimensions(
            lengthMm: Int((max(spanA, spanB) * 1_000).rounded()),
            widthMm: Int((min(spanA, spanB) * 1_000).rounded()),
            heightMm: Int((height * 1_000).rounded()),
            confidence: (pointScore * 0.55 + planeScore * 0.45),
            source: "coarse-live-mesh-bounds"
        )
    }
}

struct ReferenceMeasurement: Codable, Identifiable {
    let id: String
    let startM: [Double]
    let endM: [Double]
    let measuredMm: Double
}

struct FrameRecord: Codable {
    let index: Int
    let timestamp: Double
    let image: String
    let depth: String
    let confidence: String
    let imageWidth: Int
    let imageHeight: Int
    let depthWidth: Int
    let depthHeight: Int
    let intrinsics: [Float]
    let transform: [Float]
    let trackingState: String
    let orientation: String
    enum CodingKeys: String, CodingKey {
        case index, timestamp, depth, confidence, imageWidth, imageHeight, depthWidth, depthHeight, intrinsics, trackingState, orientation
        case image = "color"
        case transform = "cameraTransform"
    }
}

struct PlaneRecord: Codable {
    let id: String
    let classification: String
    let alignment: String
    let centerM: [Float]
    let extentM: [Float]
    let normalM: [Float]
    let transform: [Float]
    let confidence: Float
    enum CodingKeys: String, CodingKey {
        case id, classification, alignment, extentM, transform, confidence
        case centerM = "centerWorldM"
        case normalM = "normalWorld"
    }
}

struct PlaneIndex: Codable { let planes: [PlaneRecord] }

extension JSONEncoder {
    static var sindri: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        encoder.dateEncodingStrategy = .iso8601
        return encoder
    }
}

func columnMajor(_ matrix: simd_float4x4) -> [Float] {
    [matrix.columns.0.x, matrix.columns.0.y, matrix.columns.0.z, matrix.columns.0.w,
     matrix.columns.1.x, matrix.columns.1.y, matrix.columns.1.z, matrix.columns.1.w,
     matrix.columns.2.x, matrix.columns.2.y, matrix.columns.2.z, matrix.columns.2.w,
     matrix.columns.3.x, matrix.columns.3.y, matrix.columns.3.z, matrix.columns.3.w]
}
