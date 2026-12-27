import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var model: ScanAppModel
    @State private var showingScanner = false
    @State private var manualCode = ""

    var body: some View {
        NavigationStack {
            ZStack {
                Color(red: 0.045, green: 0.055, blue: 0.045).ignoresSafeArea()
                switch model.phase {
                case .pair: pair
                case .scan: scan
                case .review: review
                case .transfer: transfer
                }
            }
            .foregroundStyle(.white).tint(Color(red: 0.68, green: 0.9, blue: 0.35))
            .alert("Sindri Scan", isPresented: Binding(get: { model.error != nil }, set: { if !$0 { model.error = nil } })) { Button("知道了") { model.error = nil } } message: { Text(model.error ?? "") }
            .sheet(isPresented: $showingScanner) { QRCodeScanner { code in model.acceptPairing(code); showingScanner = false }.ignoresSafeArea() }
        }
        .preferredColorScheme(.dark)
        .task { model.preparePreview() }
    }

    private var pair: some View {
        ZStack {
            ARCameraView(model: model).ignoresSafeArea()
            LinearGradient(colors: [.black.opacity(0.55), .clear, .black.opacity(0.72)], startPoint: .top, endPoint: .bottom).ignoresSafeArea().allowsHitTesting(false)
            VStack {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("SINDRI WALL SCANNER").font(.caption.monospaced().bold())
                        Text(model.pairing.map { "已配对 · \($0.project)" } ?? "本地扫描").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    viewStylePicker
                    Button { showingScanner = true } label: { Image(systemName: "qrcode.viewfinder").font(.title2).padding(12).background(.ultraThinMaterial).clipShape(Circle()) }
                }
                Spacer()
                VStack(spacing: 12) {
                    Text(model.isSupported ? model.warning : "此设备没有所需 LiDAR 能力").font(.headline).padding(.horizontal, 18).padding(.vertical, 10).background(.black.opacity(0.65)).clipShape(Capsule())
                    Button { Task { await model.start() } } label: {
                        ZStack { Circle().fill(.white).frame(width: 88, height: 88); Circle().fill(.red).frame(width: 70, height: 70) }
                    }.disabled(!model.isSupported).accessibilityLabel("开始墙体扫描")
                    Text("点击录制 · 自动计算长 / 宽 / 高").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
            .padding(22)
        }
    }

    private var scan: some View {
        ZStack {
            ARCameraView(model: model).ignoresSafeArea()
            LinearGradient(colors: [.black.opacity(0.5), .clear, .black.opacity(0.6)], startPoint: .top, endPoint: .bottom).ignoresSafeArea().allowsHitTesting(false)
            VStack {
                VStack(spacing: 10) {
                    HStack { metric("关键帧", "\(model.frameCount)"); metric("平面", "\(model.planeCount)"); metric("网格", "\(model.meshCount)"); Spacer(); if let dimensions = model.automaticDimensions { compactDimensions(dimensions) } }
                    HStack { viewStylePicker; Spacer(); Text("实时低密度重建").font(.caption2.monospaced()).foregroundStyle(.secondary) }
                }.padding(16).background(.ultraThinMaterial).clipShape(RoundedRectangle(cornerRadius: 14))
                Spacer()
                VStack(spacing: 14) {
                    coverageGuide
                    Text(model.warning).font(.headline).padding(.horizontal, 18).padding(.vertical, 10).background(.black.opacity(0.72)).clipShape(Capsule())
                    Button { model.finish() } label: { ZStack { Circle().fill(.white).frame(width: 78, height: 78); RoundedRectangle(cornerRadius: 8).fill(.red).frame(width: 42, height: 42) } }.disabled(model.busy || model.frameCount < 5).accessibilityLabel("停止扫描")
                    Text("即使有警告，也会保留已经采集的数据").font(.caption).foregroundStyle(.secondary)
                }
            }.padding(22)
        }
    }

    private var coverageGuide: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(28), spacing: 3), count: 4), spacing: 3) {
            ForEach(0..<12, id: \.self) { index in RoundedRectangle(cornerRadius: 2).fill(Color(hue: Double(model.coverageBins[index]) * 0.32, saturation: 0.85, brightness: 0.9).opacity(0.35 + Double(model.coverageBins[index]) * 0.65)).frame(width: 28, height: 7) }
        }.accessibilityLabel("深度置信度覆盖热图")
    }

    private var review: some View {
        VStack(spacing: 22) {
            Spacer(); Image(systemName: "checkmark.circle").font(.system(size: 72, weight: .thin)).foregroundStyle(.green)
            Text("空间检查").font(.system(size: 40, weight: .semibold))
            HStack(spacing: 28) { metric("深度关键帧", "\(model.frameCount)"); metric("最终平面", "\(model.planeCount)"); metric("场景网格块", "\(model.meshCount)") }
            if let dimensions = model.automaticDimensions { dimensionCard(dimensions) }
            Text(model.packageURL?.lastPathComponent ?? "正在生成不可变包").font(.body.monospaced()).foregroundStyle(.secondary)
            if model.planeCount < 3 { Label("没有完整捕捉地面和两面墙；可以上传并在 Viewer 中查看不确定区域，也可以重新扫描。", systemImage: "exclamationmark.triangle").foregroundStyle(.yellow) }
            HStack {
                Button(model.pairing == nil ? "进入导出" : "上传到 Mac") { model.upload() }.buttonStyle(SindriButton(primary: true))
                if let package = model.packageURL { ShareLink(item: package) { Label("Files / AirDrop", systemImage: "square.and.arrow.up") }.buttonStyle(SindriButton(primary: false)) }
            }
            Text("上传成功后本机原始包不会自动删除。").font(.footnote).foregroundStyle(.secondary); Spacer()
        }.padding(32)
    }

    private var transfer: some View {
        VStack(spacing: 24) {
            Spacer(); Text(model.pairing == nil ? "离线导出" : "上传空间证据").font(.system(size: 40, weight: .semibold))
            ProgressView(value: model.uploadProgress).frame(maxWidth: 540).scaleEffect(y: 2)
            Text(model.warning).foregroundStyle(.secondary)
            if let package = model.packageURL { ShareLink(item: package) { Label("导出不可变 .sindriscan 包", systemImage: "square.and.arrow.up") }.buttonStyle(SindriButton(primary: false)) }
            Spacer()
        }.padding(32)
    }

    private func metric(_ title: String, _ value: String) -> some View { VStack(alignment: .leading) { Text(title).font(.caption2.monospaced()).foregroundStyle(.secondary); Text(value).font(.title3.monospaced().bold()) } }

    private func compactDimensions(_ value: AutomaticDimensions) -> some View {
        HStack(spacing: 14) { metric("长", metres(value.lengthMm)); metric("宽", metres(value.widthMm)); metric("高", metres(value.heightMm)) }
    }

    private func dimensionCard(_ value: AutomaticDimensions) -> some View {
        VStack(spacing: 12) {
            Text("自动空间尺寸").font(.headline)
            HStack(spacing: 34) { metric("长度", metres(value.lengthMm)); metric("宽度", metres(value.widthMm)); metric("高度", metres(value.heightMm)) }
            Text("现场快速估算 · 置信度 \(Int(value.confidence * 100))% · 制造前仍需在 Mac Viewer 确认").font(.caption).foregroundStyle(.secondary)
        }.padding(18).background(Color.white.opacity(0.06)).clipShape(RoundedRectangle(cornerRadius: 14))
    }

    private func metres(_ millimetres: Int) -> String { String(format: "%.2f m", Double(millimetres) / 1_000) }

    private var viewStylePicker: some View {
        Picker("实时视图", selection: $model.liveViewStyle) {
            ForEach(LiveViewStyle.allCases) { style in Text(style.title).tag(style) }
        }.pickerStyle(.segmented).frame(width: 190)
    }
}

struct SindriButton: ButtonStyle {
    let primary: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.body.monospaced().weight(.semibold)).padding(.horizontal, 20).padding(.vertical, 13)
            .background(primary ? Color(red: 0.68, green: 0.9, blue: 0.35) : Color.white.opacity(0.06)).foregroundStyle(primary ? .black : .white)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.white.opacity(0.2))).clipShape(RoundedRectangle(cornerRadius: 8)).opacity(configuration.isPressed ? 0.7 : 1)
    }
}
