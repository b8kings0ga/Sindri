import Foundation

struct UploadClient {
    let pairing: PairingPayload
    let session: URLSession

    init(pairing: PairingPayload, session: URLSession = .shared) { self.pairing = pairing; self.session = session }

    func upload(package: URL, manifest: ScanManifest, progress: @escaping @Sendable (Double) -> Void) async throws {
        guard pairing.expiresAt > Date() else { throw URLError(.userAuthenticationRequired) }
        let manifestData = try Data(contentsOf: package.appendingPathComponent("manifest.json"))
        _ = try await request(path: "/v1/captures", method: "POST", body: manifestData, headers: ["Content-Type": "application/json"])
        let total = max(Int64(1), manifest.files.reduce(Int64(0)) { $0 + $1.bytes }); var sent: Int64 = 0
        for file in manifest.files {
            let url = package.appendingPathComponent(file.path)
            let handle = try FileHandle(forReadingFrom: url); defer { try? handle.close() }
            var offset: Int64 = 0
            while offset < file.bytes {
                try handle.seek(toOffset: UInt64(offset))
                let data = try handle.read(upToCount: Int(min(8 * 1024 * 1024, file.bytes - offset))) ?? Data()
                guard !data.isEmpty else { throw CocoaError(.fileReadCorruptFile) }
                let end = offset + Int64(data.count) - 1
                let encoded = file.path.split(separator: "/").map { String($0).addingPercentEncoding(withAllowedCharacters: .urlPathAllowed)! }.joined(separator: "/")
                _ = try await request(path: "/v1/captures/\(manifest.captureId)/files/\(encoded)", method: "PUT", body: data, headers: ["Content-Range": "bytes \(offset)-\(end)/\(file.bytes)"])
                offset = end + 1; sent += Int64(data.count); progress(Double(sent) / Double(total))
            }
        }
        _ = try await request(path: "/v1/captures/\(manifest.captureId)/complete", method: "POST", body: Data(), headers: [:])
    }

    private func request(path: String, method: String, body: Data, headers: [String: String]) async throws -> Data {
        guard let url = URL(string: path, relativeTo: pairing.endpoint)?.absoluteURL else { throw URLError(.badURL) }
        var request = URLRequest(url: url); request.httpMethod = method; request.httpBody = body
        request.setValue("Bearer \(pairing.token)", forHTTPHeaderField: "Authorization")
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let message = (try? JSONSerialization.jsonObject(with: data) as? [String: String])?["error"] ?? "upload rejected"
            throw NSError(domain: "SindriUpload", code: (response as? HTTPURLResponse)?.statusCode ?? -1, userInfo: [NSLocalizedDescriptionKey: message])
        }
        return data
    }
}

