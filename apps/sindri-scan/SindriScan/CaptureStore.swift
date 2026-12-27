import ARKit
import AVFoundation
import Compression
import CoreImage
import Foundation
import UIKit

final class CaptureStore {
    private let fm = FileManager.default
    private let context = CIContext(options: [.useSoftwareRenderer: false])
    private(set) var packageURL: URL
    private let captureId: String
    private let deviceRecord: ScanManifest.Device
    private var frames: [FrameRecord] = []
    private var cadence = CaptureCadence(framesPerSecond: 10)
    private var videoWriter: AVAssetWriter?
    private var videoInput: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var videoStarted = false

    init(captureId: String) throws {
        self.captureId = captureId
        let device = UIDevice.current
        self.deviceRecord = .init(model: device.model, systemName: device.systemName, systemVersion: device.systemVersion, lidar: true, sceneDepth: true, meshWithClassification: true)
        packageURL = fm.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("\(captureId).sindriscan", isDirectory: true)
        try fm.createDirectory(at: packageURL.appendingPathComponent("frames", isDirectory: true), withIntermediateDirectories: true)
    }

    func append(frame: ARFrame, orientation: UIInterfaceOrientation) throws -> Int {
        try appendVideo(frame)
        guard cadence.accepts(frame.timestamp), let depth = frame.smoothedSceneDepth ?? frame.sceneDepth else { return frames.count }
        let index = frames.count
        let stem = String(format: "%06d", index)
        let imagePath = "frames/\(stem).jpg"
        let depthPath = "frames/\(stem).depth.f16z"
        let confidencePath = "frames/\(stem).confidence.u8z"
        try writeJPEG(frame.capturedImage, to: packageURL.appendingPathComponent(imagePath))
        try writeDepth(depth.depthMap, to: packageURL.appendingPathComponent(depthPath))
        try writeConfidence(depth.confidenceMap, to: packageURL.appendingPathComponent(confidencePath))
        let imageSize = CVImageBufferGetEncodedSize(frame.capturedImage)
        let record = FrameRecord(
            index: index, timestamp: frame.timestamp, image: imagePath, depth: depthPath, confidence: confidencePath,
            imageWidth: Int(imageSize.width), imageHeight: Int(imageSize.height),
            depthWidth: CVPixelBufferGetWidth(depth.depthMap), depthHeight: CVPixelBufferGetHeight(depth.depthMap),
            intrinsics: [frame.camera.intrinsics[0,0], frame.camera.intrinsics[0,1], frame.camera.intrinsics[0,2], frame.camera.intrinsics[1,0], frame.camera.intrinsics[1,1], frame.camera.intrinsics[1,2], frame.camera.intrinsics[2,0], frame.camera.intrinsics[2,1], frame.camera.intrinsics[2,2]],
            transform: columnMajor(frame.camera.transform), trackingState: tracking(frame.camera.trackingState), orientation: orientationName(orientation))
        frames.append(record)
        return frames.count
    }

    func finish(meshAnchors: [ARMeshAnchor], planeAnchors: [ARPlaneAnchor], references: [ReferenceMeasurement], automaticDimensions: AutomaticDimensions?) async throws -> URL {
        if let input = videoInput { input.markAsFinished() }
        if let writer = videoWriter, videoStarted { await writer.finishWriting() }
        try writeFramesIndex()
        try writeMesh(meshAnchors)
        try writePlanes(planeAnchors)
        let files = try indexedFiles()
        let manifest = ScanManifest(schemaVersion: 1, captureId: captureId, createdAt: Date(),
            device: deviceRecord,
            coordinateSystem: "arkit-right-handed-y-up-meters", streams: .init(video: "video.hevc.mov", frames: "frames.jsonl"),
            mesh: .init(anchors: "mesh.ply", planes: "planes.json"), automaticDimensions: automaticDimensions,
            referenceMeasurements: references, files: files)
        try JSONEncoder.sindri.encode(manifest).write(to: packageURL.appendingPathComponent("manifest.json"), options: .atomic)
        return packageURL
    }

    private func appendVideo(_ frame: ARFrame) throws {
        let buffer = frame.capturedImage
        if videoWriter == nil {
            let width = CVPixelBufferGetWidth(buffer), height = CVPixelBufferGetHeight(buffer)
            let output = packageURL.appendingPathComponent("video.hevc.mov")
            let writer = try AVAssetWriter(outputURL: output, fileType: .mov)
            let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
                AVVideoCodecKey: AVVideoCodecType.hevc, AVVideoWidthKey: width, AVVideoHeightKey: height,
                AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 10_000_000, AVVideoExpectedSourceFrameRateKey: 30]
            ])
            input.expectsMediaDataInRealTime = true
            guard writer.canAdd(input) else { throw CocoaError(.featureUnsupported) }
            writer.add(input)
            videoWriter = writer; videoInput = input
            adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
            guard writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
            writer.startSession(atSourceTime: CMTime(seconds: frame.timestamp, preferredTimescale: 1_000_000))
            videoStarted = true
        }
        let time = CMTime(seconds: frame.timestamp, preferredTimescale: 1_000_000)
        if videoInput?.isReadyForMoreMediaData == true { _ = adaptor?.append(buffer, withPresentationTime: time) }
    }

    private func writeJPEG(_ buffer: CVPixelBuffer, to url: URL) throws {
        let image = CIImage(cvPixelBuffer: buffer).oriented(.right)
        guard let cg = context.createCGImage(image, from: image.extent), let data = UIImage(cgImage: cg).jpegData(compressionQuality: 0.88) else { throw CocoaError(.fileWriteUnknown) }
        try data.write(to: url, options: .atomic)
    }

    private func writeDepth(_ buffer: CVPixelBuffer, to url: URL) throws {
        CVPixelBufferLockBaseAddress(buffer, .readOnly); defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        let width = CVPixelBufferGetWidth(buffer), height = CVPixelBufferGetHeight(buffer), stride = CVPixelBufferGetBytesPerRow(buffer) / MemoryLayout<Float>.size
        let source = CVPixelBufferGetBaseAddress(buffer)!.assumingMemoryBound(to: Float.self)
        var values: [Float] = []; values.reserveCapacity(width * height)
        for y in 0..<height { for x in 0..<width { values.append(source[y * stride + x]) } }
        let output = encodeFloat16LittleEndian(values)
        try zlib(output).write(to: url, options: .atomic)
    }

    private func writeConfidence(_ buffer: CVPixelBuffer?, to url: URL) throws {
        guard let buffer else { try zlib(Data()).write(to: url, options: .atomic); return }
        CVPixelBufferLockBaseAddress(buffer, .readOnly); defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        let width = CVPixelBufferGetWidth(buffer), height = CVPixelBufferGetHeight(buffer), stride = CVPixelBufferGetBytesPerRow(buffer)
        let source = CVPixelBufferGetBaseAddress(buffer)!.assumingMemoryBound(to: UInt8.self)
        var data = Data(capacity: width * height)
        for y in 0..<height { data.append(source.advanced(by: y * stride), count: width) }
        try zlib(data).write(to: url, options: .atomic)
    }

    private func zlib(_ data: Data) throws -> Data {
        guard !data.isEmpty else { return Data() }
        var output = Data(count: max(64, data.count + data.count / 10 + 64))
        let count = output.withUnsafeMutableBytes { destination in data.withUnsafeBytes { source in
            compression_encode_buffer(destination.bindMemory(to: UInt8.self).baseAddress!, destination.count,
                source.bindMemory(to: UInt8.self).baseAddress!, source.count, nil, COMPRESSION_ZLIB)
        }}
        guard count > 0 else { throw CocoaError(.fileWriteUnknown) }
        output.count = count
        return output
    }

    private func writeFramesIndex() throws {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        var output = Data()
        for frame in frames { output.append(try encoder.encode(frame)); output.append(0x0a) }
        try output.write(to: packageURL.appendingPathComponent("frames.jsonl"), options: .atomic)
    }

    private func writePlanes(_ anchors: [ARPlaneAnchor]) throws {
        let records = anchors.map { anchor -> PlaneRecord in
            let normal4 = anchor.transform * simd_float4(0, 1, 0, 0)
            let center4 = anchor.transform * simd_float4(anchor.center.x, anchor.center.y, anchor.center.z, 1)
            return PlaneRecord(id: anchor.identifier.uuidString.lowercased(), classification: String(describing: anchor.classification), alignment: anchor.alignment == .horizontal ? "horizontal" : "vertical", centerM: [center4.x, center4.y, center4.z], extentM: [anchor.extent.x, anchor.extent.y, anchor.extent.z], normalM: [normal4.x, normal4.y, normal4.z], transform: columnMajor(anchor.transform), confidence: 0.75)
        }
        try JSONEncoder.sindri.encode(PlaneIndex(planes: records)).write(to: packageURL.appendingPathComponent("planes.json"), options: .atomic)
    }

    private func writeMesh(_ anchors: [ARMeshAnchor]) throws {
        var vertices: [SIMD3<Float>] = []; var faces: [(Int, Int, Int, UInt8)] = []
        for anchor in anchors {
            let geometry = anchor.geometry, base = vertices.count
            for i in 0..<geometry.vertices.count {
                let raw: (Float, Float, Float) = geometry.vertices[Int32(i)]
                let local = SIMD3<Float>(raw.0, raw.1, raw.2)
                let world = anchor.transform * simd_float4(local.x, local.y, local.z, 1)
                vertices.append(SIMD3(world.x, world.y, world.z))
            }
            for face in 0..<geometry.faces.count {
                let indices = geometry.faces[face]
                guard indices.count >= 3 else { continue }
                let classification: UInt8 = geometry.classification?[Int32(face)] ?? 0
                faces.append((base + Int(indices[0]), base + Int(indices[1]), base + Int(indices[2]), classification))
            }
        }
        var header = "ply\nformat binary_little_endian 1.0\nelement vertex \(vertices.count)\nproperty float x\nproperty float y\nproperty float z\nelement face \(faces.count)\nproperty list uchar int vertex_indices\nproperty uchar classification\nend_header\n"
        var data = Data(header.utf8)
        for vertex in vertices { for value in [vertex.x, vertex.y, vertex.z] { var little = value.bitPattern.littleEndian; data.append(Data(bytes: &little, count: 4)) } }
        for face in faces { data.append(3); for value in [face.0, face.1, face.2] { var little = Int32(value).littleEndian; data.append(Data(bytes: &little, count: 4)) }; data.append(face.3) }
        try data.write(to: packageURL.appendingPathComponent("mesh.ply"), options: .atomic)
    }

    private func indexedFiles() throws -> [CaptureFile] {
        let keys: [(String, String)] = [("video.hevc.mov", "video/quicktime"), ("frames.jsonl", "application/x-ndjson"), ("mesh.ply", "model/ply"), ("planes.json", "application/json")]
        var records = try keys.map { try fileRecord(path: $0.0, type: $0.1) }
        for frame in frames { records.append(try fileRecord(path: frame.image, type: "image/jpeg")); records.append(try fileRecord(path: frame.depth, type: "application/vnd.sindri.depth-float16+zlib")); records.append(try fileRecord(path: frame.confidence, type: "application/vnd.sindri.confidence-uint8+zlib")) }
        return records.sorted { $0.path < $1.path }
    }

    private func fileRecord(path: String, type: String) throws -> CaptureFile {
        let url = packageURL.appendingPathComponent(path), bytes = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
        return CaptureFile(path: path, bytes: Int64(bytes), sha256: try Hashing.sha256(url), mediaType: type)
    }

    private func tracking(_ state: ARCamera.TrackingState) -> String {
        switch state { case .normal: return "normal"; case .notAvailable: return "not_available"; case .limited(let reason): return "limited:\(reason)" }
    }
    private func orientationName(_ value: UIInterfaceOrientation) -> String { String(describing: value) }
}
