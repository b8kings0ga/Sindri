import ARKit
import AVFoundation
import Foundation
import SwiftUI

final class ScanAppModel: NSObject, ObservableObject, ARSessionDelegate {
    enum Phase { case pair, scan, review, transfer }
    @Published var phase: Phase = .pair
    @Published var pairing: PairingPayload?
    @Published var packageURL: URL?
    @Published var frameCount = 0
    @Published var planeCount = 0
    @Published var meshCount = 0
    @Published var automaticDimensions: AutomaticDimensions?
    @Published var liveViewStyle: LiveViewStyle = .composite
    @Published var coverageBins = Array(repeating: Float(0), count: 12)
    @Published var warning = "先扫描 Mac 上的配对二维码，或直接离线扫描"
    @Published var uploadProgress = 0.0
    @Published var busy = false
    @Published var error: String?
    @Published var isSupported = ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) && ARWorldTrackingConfiguration.supportsSceneReconstruction(.meshWithClassification)

    let session = ARSession()
    private let captureQueue = DispatchQueue(label: "com.sindri.scan.capture", qos: .userInitiated)
    private var store: CaptureStore?
    private var meshAnchors: [UUID: ARMeshAnchor] = [:]
    private var planeAnchors: [UUID: ARPlaneAnchor] = [:]
    private var references: [ReferenceMeasurement] = []
    private var previousPosition: SIMD3<Float>?
    private var captureOrientation: UIInterfaceOrientation = .portrait
    private var lastDimensionUpdate = 0.0

    override init() { super.init(); session.delegateQueue = captureQueue; session.delegate = self }

    @MainActor func preparePreview() {
        guard isSupported, phase == .pair else { return }
        let config = wallConfiguration()
        session.run(config)
        warning = "对准墙角，点击下方按钮开始记录"
    }

    @MainActor func acceptPairing(_ value: String) {
        do {
            guard let data = value.data(using: .utf8) else { throw CocoaError(.fileReadCorruptFile) }
            let decoder = JSONDecoder(); decoder.dateDecodingStrategy = .custom { decoder in
                let value = try decoder.singleValueContainer().decode(String.self)
                let fractional = ISO8601DateFormatter(); fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
                let plain = ISO8601DateFormatter()
                guard let date = fractional.date(from: value) ?? plain.date(from: value) else { throw DecodingError.dataCorruptedError(in: try decoder.singleValueContainer(), debugDescription: "Invalid ISO-8601 date") }
                return date
            }
            let payload = try decoder.decode(PairingPayload.self, from: data)
            guard payload.schemaVersion == 1, payload.expiresAt > Date(), payload.token.count == 64 else { throw URLError(.userAuthenticationRequired) }
            pairing = payload; warning = "已配对 \(payload.project)，可以开始扫描"; error = nil
        } catch { self.error = "配对码无效：\(error.localizedDescription)" }
    }

    @MainActor func start() async {
        guard isSupported else { error = "此设备不支持 sceneDepth + meshWithClassification，无法创建制造证据。"; return }
        guard AVCaptureDevice.authorizationStatus(for: .video) != .denied else { error = "相机权限被拒绝，请在设置中开启。"; return }
        if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined { _ = await AVCaptureDevice.requestAccess(for: .video) }
        guard storageAvailable() > 2_000_000_000 else { error = "可用存储低于 2 GB，无法安全开始扫描。"; return }
        guard ProcessInfo.processInfo.thermalState != .critical else { error = "设备温度过高，请冷却后再开始扫描。"; return }
        do {
            let id = UUID().uuidString.lowercased(); store = try CaptureStore(captureId: id)
            captureOrientation = interfaceOrientation()
            meshAnchors.removeAll(); planeAnchors.removeAll(); frameCount = 0; planeCount = 0; meshCount = 0; automaticDimensions = nil
            let config = wallConfiguration()
            session.run(config, options: [.resetTracking, .removeExistingAnchors]); phase = .scan; warning = "缓慢覆盖墙脚、墙角和墙顶"
        } catch { self.error = error.localizedDescription }
    }

    @MainActor func finish() {
        guard store != nil, !busy else { return }; busy = true; session.pause()
        captureQueue.async {
            guard let store = self.store else { return }
            self.store = nil
            let meshes = Array(self.meshAnchors.values), planes = Array(self.planeAnchors.values), references = self.references
            let dimensions = self.estimateDimensions(meshes: meshes, planes: planes)
            Task.detached {
                do { let package = try await store.finish(meshAnchors: meshes, planeAnchors: planes, references: references, automaticDimensions: dimensions); await MainActor.run { self.automaticDimensions = dimensions; self.packageURL = package; self.phase = .review; self.busy = false } }
                catch { await MainActor.run { self.error = error.localizedDescription; self.busy = false } }
            }
        }
    }

    @MainActor func upload() {
        guard let pairing, let packageURL else { phase = .transfer; return }
        busy = true; phase = .transfer
        Task {
            do {
                let decoder = JSONDecoder(); decoder.dateDecodingStrategy = .iso8601
                let manifest = try decoder.decode(ScanManifest.self, from: Data(contentsOf: packageURL.appendingPathComponent("manifest.json")))
                try await UploadClient(pairing: pairing).upload(package: packageURL, manifest: manifest) { value in Task { @MainActor in self.uploadProgress = value } }
                warning = "上传完成；原始包仍保留在本机，只有你主动删除才会移除。"
            } catch { self.error = error.localizedDescription }
            busy = false
        }
    }

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard let store else { return }
        do {
            let count = try store.append(frame: frame, orientation: captureOrientation)
            let coverage = depthCoverage(frame.smoothedSceneDepth ?? frame.sceneDepth)
            DispatchQueue.main.async {
                self.frameCount = count; self.coverageBins = zip(self.coverageBins, coverage.bins).map { max($0.0 * 0.92, $0.1) }; self.updateGuidance(frame, nearRatio: coverage.nearRatio)
                if count > 0 && count % 30 == 0 && self.storageAvailable() < 250_000_000 { self.warning = "存储即将耗尽：正在安全结束并封装已有数据"; self.finish() }
            }
        } catch { DispatchQueue.main.async { self.error = error.localizedDescription } }
    }

    func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { update(anchors) }
    func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { update(anchors) }
    private func update(_ anchors: [ARAnchor]) {
        for anchor in anchors { if let mesh = anchor as? ARMeshAnchor { meshAnchors[mesh.identifier] = mesh }; if let plane = anchor as? ARPlaneAnchor { planeAnchors[plane.identifier] = plane } }
        let meshes = meshAnchors.count, planes = planeAnchors.count
        let now = ProcessInfo.processInfo.systemUptime
        let shouldEstimate = store != nil && now - lastDimensionUpdate >= 0.4
        if shouldEstimate { lastDimensionUpdate = now }
        let dimensions = shouldEstimate ? estimateDimensions(meshes: Array(meshAnchors.values), planes: Array(planeAnchors.values)) : nil
        DispatchQueue.main.async { self.meshCount = meshes; self.planeCount = planes; if let dimensions { self.automaticDimensions = dimensions } }
    }

    func sessionWasInterrupted(_ session: ARSession) { DispatchQueue.main.async { self.warning = "扫描被系统中断；已采证据保留，等待恢复" } }
    func sessionInterruptionEnded(_ session: ARSession) { DispatchQueue.main.async { self.warning = "扫描已恢复；请先覆盖一个已有区域以恢复定位" } }

    @MainActor private func updateGuidance(_ frame: ARFrame, nearRatio: Double) {
        if ProcessInfo.processInfo.thermalState == .serious || ProcessInfo.processInfo.thermalState == .critical { warning = "设备温度过高：可以带警告结束并保留已采数据"; return }
        if case .limited = frame.camera.trackingState { warning = "跟踪不稳定：回到已有纹理区域并放慢移动"; return }
        if let intensity = frame.lightEstimate?.ambientIntensity, intensity < 200 { warning = "光线较暗：增加现场照明"; return }
        if nearRatio > 0.35 { warning = "距离过近：后退到 0.3 米以上再覆盖此区域"; return }
        let position = frame.camera.transform.columns.3.xyz
        if let previousPosition, simd_distance(position, previousPosition) > 0.08 { warning = "移动过快：请放慢并保持墙面在画面内" }
        else if planeCount < 3 { warning = "继续覆盖地面和两面墙，特别是墙脚与墙顶" }
        else { warning = "覆盖正常；请补扫热图较暗区域" }
        previousPosition = position
    }

    private func depthCoverage(_ depth: ARDepthData?) -> (bins: [Float], nearRatio: Double) {
        guard let depth else { return (Array(repeating: 0, count: 12), 0) }
        let confidence = depth.confidenceMap, depthMap = depth.depthMap
        CVPixelBufferLockBaseAddress(depthMap, .readOnly); if let confidence { CVPixelBufferLockBaseAddress(confidence, .readOnly) }
        defer { CVPixelBufferUnlockBaseAddress(depthMap, .readOnly); if let confidence { CVPixelBufferUnlockBaseAddress(confidence, .readOnly) } }
        let width = CVPixelBufferGetWidth(depthMap), height = CVPixelBufferGetHeight(depthMap), depthStride = CVPixelBufferGetBytesPerRow(depthMap) / MemoryLayout<Float>.size
        let values = CVPixelBufferGetBaseAddress(depthMap)!.assumingMemoryBound(to: Float.self)
        let confidenceValues = confidence.flatMap { CVPixelBufferGetBaseAddress($0)?.assumingMemoryBound(to: UInt8.self) }, confidenceStride = confidence.map(CVPixelBufferGetBytesPerRow) ?? 0
        var bins = Array(repeating: Float(0), count: 12); var near = 0; var samples = 0
        for row in 0..<3 { for column in 0..<4 {
            var good = 0, total = 0
            for y in stride(from: row * height / 3, to: (row + 1) * height / 3, by: 8) { for x in stride(from: column * width / 4, to: (column + 1) * width / 4, by: 8) {
                let value = values[y * depthStride + x], confidenceValue = confidenceValues.map { $0[y * confidenceStride + x] } ?? 2
                if value.isFinite && value > 0.15 && value < 5 && confidenceValue >= 1 { good += 1 }
                if value > 0.15 && value < 0.3 { near += 1 }; total += 1; samples += 1
            }}
            bins[row * 4 + column] = total == 0 ? 0 : Float(good) / Float(total)
        }}
        return (bins, samples > 0 ? Double(near) / Double(samples) : 0)
    }

    @MainActor private func storageAvailable() -> Int64 { Int64((try? FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage) ?? 0) }
    @MainActor private func interfaceOrientation() -> UIInterfaceOrientation { UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.interfaceOrientation }.first ?? .portrait }

    private func wallConfiguration() -> ARWorldTrackingConfiguration {
        let config = ARWorldTrackingConfiguration()
        config.worldAlignment = .gravity
        config.frameSemantics = [.sceneDepth]
        config.sceneReconstruction = .meshWithClassification
        config.planeDetection = [.horizontal, .vertical]
        config.environmentTexturing = .none
        return config
    }

    private func estimateDimensions(meshes: [ARMeshAnchor], planes: [ARPlaneAnchor]) -> AutomaticDimensions? {
        var points: [SIMD3<Float>] = []
        points.reserveCapacity(meshes.count * 180)
        for anchor in meshes {
            let vertices = anchor.geometry.vertices
            let step = max(1, vertices.count / 180)
            for index in stride(from: 0, to: vertices.count, by: step) {
                let raw: (Float, Float, Float) = vertices[Int32(index)]
                let world = anchor.transform * SIMD4<Float>(raw.0, raw.1, raw.2, 1)
                points.append(SIMD3(world.x, world.y, world.z))
            }
        }
        let floor = planes.filter { $0.classification == .floor }.max { planeArea($0) < planeArea($1) }
        let wall = planes.filter { $0.alignment == .vertical }.max { planeArea($0) < planeArea($1) }
        let floorY = floor.map { ($0.transform * SIMD4<Float>($0.center.x, $0.center.y, $0.center.z, 1)).y }
        let wallAxis = wall.map { anchor -> SIMD3<Float> in
            let normal = anchor.transform * SIMD4<Float>(0, 1, 0, 0)
            return simd_cross(SIMD3<Float>(0, 1, 0), SIMD3(normal.x, 0, normal.z))
        }
        return DimensionEstimator.estimate(points: points, horizontalAxis: wallAxis, floorY: floorY, planeCount: planes.count)
    }

    private func planeArea(_ plane: ARPlaneAnchor) -> Float { max(plane.extent.x, 0.01) * max(plane.extent.z, 0.01) }
}

private extension SIMD4 where Scalar == Float { var xyz: SIMD3<Float> { SIMD3(x, y, z) } }

struct ARCameraView: UIViewRepresentable {
    @ObservedObject var model: ScanAppModel
    func makeCoordinator() -> Coordinator { Coordinator(model: model) }
    func makeUIView(context: Context) -> ARSCNView {
        let view = ARSCNView(frame: .zero); view.session = model.session; view.delegate = context.coordinator; view.automaticallyUpdatesLighting = true
        view.debugOptions = []; return view
    }
    func updateUIView(_ uiView: ARSCNView, context: Context) { context.coordinator.apply(style: model.liveViewStyle, to: uiView) }

    final class Coordinator: NSObject, ARSCNViewDelegate {
        private weak var model: ScanAppModel?
        init(model: ScanAppModel) { self.model = model }

        func apply(style: LiveViewStyle, to view: ARSCNView) {
            view.scene.background.contents = style == .model ? UIColor(red: 0.025, green: 0.035, blue: 0.045, alpha: 1) : nil
            view.scene.rootNode.enumerateChildNodes { node, _ in
                guard node.name == "coarse-wall-mesh" else { return }
                node.geometry?.materials.forEach { material in
                    if material.name == "mesh-surface" { material.transparency = style == .model ? 0.78 : 0.34 }
                    if material.name == "mesh-wire" { material.transparency = style == .model ? 1 : 0.82 }
                }
            }
        }

        func renderer(_ renderer: SCNSceneRenderer, nodeFor anchor: ARAnchor) -> SCNNode? {
            if let mesh = anchor as? ARMeshAnchor { return meshNode(mesh) }
            guard let plane = anchor as? ARPlaneAnchor else { return nil }
            let geometry = SCNPlane(width: CGFloat(max(plane.extent.x, 0.02)), height: CGFloat(max(max(plane.extent.y, plane.extent.z), 0.02)))
            geometry.firstMaterial?.diffuse.contents = plane.classification == .floor ? UIColor.systemGreen.withAlphaComponent(0.18) : UIColor.systemCyan.withAlphaComponent(0.16)
            geometry.firstMaterial?.isDoubleSided = true
            let node = SCNNode(geometry: geometry); node.name = "captured-plane"; node.eulerAngles.x = -.pi / 2
            node.position = SCNVector3(plane.center.x, plane.center.y, plane.center.z); return node
        }
        func renderer(_ renderer: SCNSceneRenderer, didUpdate node: SCNNode, for anchor: ARAnchor) {
            if let mesh = anchor as? ARMeshAnchor { node.geometry = meshGeometry(mesh); return }
            guard let plane = anchor as? ARPlaneAnchor, let geometry = node.geometry as? SCNPlane else { return }
            geometry.width = CGFloat(max(plane.extent.x, 0.02)); geometry.height = CGFloat(max(max(plane.extent.y, plane.extent.z), 0.02))
            node.position = SCNVector3(plane.center.x, plane.center.y, plane.center.z)
        }

        private func meshNode(_ anchor: ARMeshAnchor) -> SCNNode {
            let node = SCNNode(geometry: meshGeometry(anchor))
            node.name = "coarse-wall-mesh"
            return node
        }

        private func meshGeometry(_ anchor: ARMeshAnchor) -> SCNGeometry {
            let mesh = anchor.geometry
            let source = SCNGeometrySource(buffer: mesh.vertices.buffer, vertexFormat: .float3, semantic: .vertex,
                vertexCount: mesh.vertices.count, dataOffset: mesh.vertices.offset, dataStride: mesh.vertices.stride)
            let step = max(1, mesh.faces.count / 1_500)
            var indices = Data(capacity: ((mesh.faces.count + step - 1) / step) * 12)
            var primitiveCount = 0
            for face in stride(from: 0, to: mesh.faces.count, by: step) {
                let triangle = mesh.faces[face]
                guard triangle.count >= 3 else { continue }
                for index in triangle.prefix(3) { var little = UInt32(index).littleEndian; indices.append(Data(bytes: &little, count: 4)) }
                primitiveCount += 1
            }
            let element = SCNGeometryElement(data: indices, primitiveType: .triangles, primitiveCount: primitiveCount, bytesPerIndex: 4)
            let geometry = SCNGeometry(sources: [source], elements: [element, element])
            let surface = SCNMaterial(); surface.name = "mesh-surface"; surface.diffuse.contents = UIColor(red: 0.08, green: 0.78, blue: 0.72, alpha: 1)
            surface.isDoubleSided = true; surface.lightingModel = .physicallyBased; surface.roughness.contents = 0.82
            let wire = SCNMaterial(); wire.name = "mesh-wire"; wire.diffuse.contents = UIColor(red: 0.55, green: 1, blue: 0.88, alpha: 1)
            wire.isDoubleSided = true; wire.fillMode = .lines; wire.lightingModel = .constant
            let style = model?.liveViewStyle ?? .composite
            surface.transparency = style == .model ? 0.78 : 0.34
            wire.transparency = style == .model ? 1 : 0.82
            geometry.materials = [surface, wire]
            return geometry
        }
    }
}
