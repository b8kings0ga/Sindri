import ARKit
import Foundation

struct CaptureCadence {
    private(set) var nextTimestamp = 0.0
    let interval: Double
    init(framesPerSecond: Double = 10) { interval = 1 / framesPerSecond }
    mutating func accepts(_ timestamp: Double) -> Bool {
        guard timestamp + 0.0001 >= nextTimestamp else { return false }
        nextTimestamp = timestamp + interval
        return true
    }
}

enum CaptureHealth: Equatable {
    case ready
    case lowStorage
    case trackingLimited
    case interrupted

    static func evaluate(availableBytes: Int64, trackingNormal: Bool, interrupted: Bool) -> CaptureHealth {
        if interrupted { return .interrupted }
        if availableBytes < 250_000_000 { return .lowStorage }
        if !trackingNormal { return .trackingLimited }
        return .ready
    }
}

func encodeFloat16LittleEndian(_ values: [Float]) -> Data {
    var output = Data(capacity: values.count * 2)
    for value in values { var bits = Float16(value).bitPattern.littleEndian; output.append(Data(bytes: &bits, count: 2)) }
    return output
}

