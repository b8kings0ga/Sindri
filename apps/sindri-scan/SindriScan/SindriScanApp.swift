import SwiftUI

@main
struct SindriScanApp: App {
    @StateObject private var model = ScanAppModel()

    var body: some Scene {
        WindowGroup { ContentView().environmentObject(model) }
    }
}

