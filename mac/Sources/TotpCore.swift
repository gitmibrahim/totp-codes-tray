// TotpCore.swift - Core logic for TOTP Codes Tray (macOS)
//
// Zero external dependencies (Foundation, CommonCrypto, Security only).
// Mirrors TotpTray.cs and linux/totp_core.py:
// - RFC 6238 / RFC 4226 TOTP (HMAC-SHA1, 30s period, 6 digits)
// - Encrypted local storage (macOS Keychain master key, 0600 keyfile fallback;
//   authenticated Encrypt-then-MAC HMAC-SHA256-CTR stream cipher, v1 format)
// - otpauth://totp/... and otpauth-migration://offline?data=... import & export
// - Settings, Application Support paths, LaunchAgent autostart, shortcut parsing
// - GitHub Releases auto-updater (.dmg / .zip download, install, and relaunch)

import CommonCrypto
import Darwin
import Foundation
import Security

// MARK: - Constants

enum AppConfig {
    static let appName = "TOTP Codes Tray"
    static let appId = "totp-codes-tray"
    static let bundleId = "com.gitmibrahim.totp-codes-tray"
    static let appVersion = "1.8.1"
    static let repoOwner = "gitmibrahim"
    static let repoName = "totp-codes-tray"
    static let defaultShortcut = "Ctrl+Cmd+T"
    static let base32Alphabet = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
    static let storeEntropy = Data("TOTP Codes Tray".utf8)
}

// MARK: - Paths

enum AppPaths {
    static func appSupportDir() -> URL {
        let fm = FileManager.default
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support", isDirectory: true)
        return base.appendingPathComponent(AppConfig.appName, isDirectory: true)
    }

    static func storeFile() -> URL {
        appSupportDir().appendingPathComponent("accounts.dat")
    }

    static func undoFile() -> URL {
        appSupportDir().appendingPathComponent("undo.dat")
    }

    static func keyFile() -> URL {
        appSupportDir().appendingPathComponent(".store.key")
    }

    static func settingsFile() -> URL {
        appSupportDir().appendingPathComponent("settings.txt")
    }

    static func runtimeSocket() -> String {
        appSupportDir().appendingPathComponent("app.sock").path
    }

    static func legacyDir() -> URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".totp", isDirectory: true)
    }

    static func launchAgentsDir() -> URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents", isDirectory: true)
    }

    static func launchAgentFile() -> URL {
        launchAgentsDir().appendingPathComponent("\(AppConfig.bundleId).plist")
    }

    static func ensureAppSupportDir() {
        let dir = appSupportDir()
        try? FileManager.default.createDirectory(
            at: dir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
    }

    static func writePrivateFile(_ data: Data, to url: URL) throws {
        let fm = FileManager.default
        let dir = url.deletingLastPathComponent()
        try? fm.createDirectory(
            at: dir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        let tmp = dir.appendingPathComponent(".\(url.lastPathComponent).tmp-\(UUID().uuidString)")
        let fd = Darwin.open(tmp.path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        guard fd >= 0 else {
            throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno), userInfo: [NSLocalizedDescriptionKey: "Failed to create secure temp file"])
        }
        var writeFailed = false
        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var remaining = rawBuf.count
            var offset = 0
            while remaining > 0 {
                let n = Darwin.write(fd, base.advanced(by: offset), remaining)
                if n <= 0 {
                    writeFailed = true
                    break
                }
                offset += n
                remaining -= n
            }
        }
        if !writeFailed {
            _ = Darwin.fsync(fd)
        }
        Darwin.close(fd)
        if writeFailed {
            Darwin.unlink(tmp.path)
            throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno), userInfo: [NSLocalizedDescriptionKey: "Failed to write secure file"])
        }
        if Darwin.rename(tmp.path, url.path) != 0 {
            let err = Int(errno)
            Darwin.unlink(tmp.path)
            throw NSError(domain: NSPOSIXErrorDomain, code: err, userInfo: [NSLocalizedDescriptionKey: "Failed to replace file"])
        }
    }

    static func appBundleURL() -> URL? {
        let url = Bundle.main.bundleURL
        if url.pathExtension.lowercased() == "app" {
            return url
        }
        return nil
    }

    static func executablePath() -> String {
        if let bundle = appBundleURL() {
            let exe = bundle.appendingPathComponent("Contents/MacOS/\(AppConfig.appName)").path
            if FileManager.default.isExecutableFile(atPath: exe) {
                return exe
            }
        }
        return CommandLine.arguments.first ?? "/Applications/\(AppConfig.appName).app/Contents/MacOS/\(AppConfig.appName)"
    }
}

// MARK: - Settings

final class Settings {
    static var exists: Bool = false
    static var dark: Bool = false
    static var shortcut: String = AppConfig.defaultShortcut

    static func load() {
        let url = AppPaths.settingsFile()
        exists = FileManager.default.fileExists(atPath: url.path)
        guard exists, let content = try? String(contentsOf: url, encoding: .utf8) else {
            return
        }
        for rawLine in content.components(separatedBy: .newlines) {
            guard let eq = rawLine.firstIndex(of: "=") else { continue }
            let k = rawLine[..<eq].trimmingCharacters(in: .whitespaces)
            let v = rawLine[rawLine.index(after: eq)...].trimmingCharacters(in: .whitespaces)
            if k == "theme" {
                dark = (v == "dark")
            } else if k == "shortcut" {
                shortcut = v
            }
        }
    }

    static func save() {
        AppPaths.ensureAppSupportDir()
        let url = AppPaths.settingsFile()
        let data = "theme=\(dark ? "dark" : "light")\nshortcut=\(shortcut)\n"
        do {
            try AppPaths.writePrivateFile(Data(data.utf8), to: url)
            exists = true
        } catch {
            // ignore write error
        }
    }
}

// MARK: - LaunchAgent Autostart

enum Startup {
    static func isOn() -> Bool {
        FileManager.default.fileExists(atPath: AppPaths.launchAgentFile().path)
    }

    static func set(_ on: Bool) {
        let fm = FileManager.default
        let plistURL = AppPaths.launchAgentFile()
        if on {
            let dir = AppPaths.launchAgentsDir()
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let exe = xmlEscape(AppPaths.executablePath())
            let plist = """
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0">
            <dict>
                <key>Label</key>
                <string>\(AppConfig.bundleId)</string>
                <key>ProgramArguments</key>
                <array>
                    <string>\(exe)</string>
                </array>
                <key>RunAtLoad</key>
                <true/>
                <key>KeepAlive</key>
                <false/>
                <key>ProcessType</key>
                <string>Interactive</string>
            </dict>
            </plist>
            """
            try? plist.write(to: plistURL, atomically: true, encoding: .utf8)
        } else {
            try? fm.removeItem(at: plistURL)
        }
    }

    private static func xmlEscape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
            .replacingOccurrences(of: "'", with: "&apos;")
    }
}

// MARK: - TOTP (RFC 6238 / RFC 4226)

enum Totp {
    private static let lookupTable: [Int] = {
        var t = [Int](repeating: -1, count: 128)
        for (i, ch) in AppConfig.base32Alphabet.enumerated() {
            if let ascii = ch.asciiValue {
                t[Int(ascii)] = i
            }
        }
        return t
    }()

    static func normalize(_ key: String?) -> String {
        guard let key = key else { return "" }
        var out = String()
        out.reserveCapacity(key.count)
        for ch in key {
            if ch == " " || ch == "-" || ch == "\t" || ch == "\r" || ch == "\n" {
                continue
            }
            out.append(contentsOf: ch.uppercased())
        }
        return out
    }

    static func isValid(_ key: String) -> Bool {
        guard !key.isEmpty else { return false }
        if key.range(of: #"^[A-Z2-7]+=*$"#, options: .regularExpression) == nil {
            return false
        }
        guard let decoded = decode(key) else { return false }
        return !decoded.isEmpty
    }

    static func decode(_ key: String) -> Data? {
        var stripped = key
        while stripped.hasSuffix("=") {
            stripped.removeLast()
        }
        var out = Data()
        out.reserveCapacity(stripped.count * 5 / 8)
        var buf: Int = 0
        var bits: Int = 0
        for scalar in stripped.unicodeScalars {
            let code = Int(scalar.value)
            guard code >= 0 && code < 128 else { return nil }
            let val = lookupTable[code]
            guard val >= 0 else { return nil }
            buf = (buf << 5) | val
            bits += 5
            if bits >= 8 {
                bits -= 8
                out.append(UInt8((buf >> bits) & 0xFF))
                buf &= (1 << bits) - 1
            }
        }
        return out
    }

    static func encode(_ data: Data) -> String {
        guard !data.isEmpty else { return "" }
        var out = String()
        out.reserveCapacity((data.count * 8 + 4) / 5)
        var buf: Int = 0
        var bits: Int = 0
        for byte in data {
            buf = (buf << 8) | Int(byte)
            bits += 8
            while bits >= 5 {
                bits -= 5
                out.append(AppConfig.base32Alphabet[(buf >> bits) & 0x1F])
                buf &= (1 << bits) - 1
            }
        }
        if bits > 0 {
            out.append(AppConfig.base32Alphabet[(buf << (5 - bits)) & 0x1F])
        }
        return out
    }

    static func code(secret: Data?, counter: Int64) -> String {
        guard let secret = secret, !secret.isEmpty else { return "" }
        var be = counter.bigEndian
        var msg = Data(bytes: &be, count: 8)
        var digest = [UInt8](repeating: 0, count: Int(CC_SHA1_DIGEST_LENGTH))
        secret.withUnsafeBytes { secBuf in
            msg.withUnsafeMutableBytes { msgBuf in
                CCHmac(
                    CCHmacAlgorithm(kCCHmacAlgSHA1),
                    secBuf.baseAddress,
                    secBuf.count,
                    msgBuf.baseAddress,
                    msgBuf.count,
                    &digest
                )
            }
        }
        let offset = Int(digest[19] & 0x0F)
        let n = (UInt32(digest[offset] & 0x7F) << 24)
            | (UInt32(digest[offset + 1]) << 16)
            | (UInt32(digest[offset + 2]) << 8)
            | UInt32(digest[offset + 3])
        return String(format: "%06u", n % 1_000_000)
    }
}

// MARK: - Accounts & Encrypted Store (Keychain + HMAC-SHA256-CTR)

final class Account {
    var name: String
    var key: String
    var secret: Data?
    var counter: Int64 = -1
    var code: String = ""

    init(name: String, key: String, secret: Data?) {
        self.name = name
        self.key = key
        self.secret = secret
    }
}

private enum StoreCrypto {
    static func hmacSHA256(key: Data, data: Data) -> Data {
        var digest = [UInt8](repeating: 0, count: Int(CC_SHA256_DIGEST_LENGTH))
        key.withUnsafeBytes { keyBuf in
            data.withUnsafeBytes { dataBuf in
                CCHmac(
                    CCHmacAlgorithm(kCCHmacAlgSHA256),
                    keyBuf.baseAddress,
                    keyBuf.count,
                    dataBuf.baseAddress,
                    dataBuf.count,
                    &digest
                )
            }
        }
        return Data(digest)
    }

    static func deriveSubkey(master: Data, label: String) -> Data {
        var payload = Data(label.utf8)
        payload.append(AppConfig.storeEntropy)
        return hmacSHA256(key: master, data: payload)
    }

    static func randomBytes(count: Int) -> Data {
        var bytes = [UInt8](repeating: 0, count: count)
        let status = SecRandomCopyBytes(kSecRandomDefault, count, &bytes)
        if status != errSecSuccess {
            for i in 0..<count {
                bytes[i] = UInt8.random(in: 0...255)
            }
        }
        return Data(bytes)
    }

    static func ctrXor(key: Data, nonce: Data, input: Data) -> Data {
        var out = Data(count: input.count)
        var blockIdx: UInt64 = 0
        var pos = 0
        let n = input.count
        while pos < n {
            var blockInput = nonce
            var be = blockIdx.bigEndian
            withUnsafeBytes(of: &be) { blockInput.append(contentsOf: $0) }
            let ks = hmacSHA256(key: key, data: blockInput)
            let end = min(n, pos + ks.count)
            for i in pos..<end {
                out[i] = input[i] ^ ks[i - pos]
            }
            pos = end
            blockIdx += 1
        }
        return out
    }

    static func constantTimeEqual(_ a: Data, _ b: Data) -> Bool {
        guard a.count == b.count else { return false }
        var diff: UInt8 = 0
        for i in 0..<a.count {
            diff |= a[i] ^ b[i]
        }
        return diff == 0
    }

    static func encrypt(master: Data, plaintext: Data) -> String {
        let encKey = deriveSubkey(master: master, label: "enc:")
        let macKey = deriveSubkey(master: master, label: "mac:")
        let nonce = randomBytes(count: 16)
        let ct = ctrXor(key: encKey, nonce: nonce, input: plaintext)
        var macInput = Data("v1".utf8)
        macInput.append(nonce)
        macInput.append(ct)
        let tag = hmacSHA256(key: macKey, data: macInput)
        var combined = Data()
        combined.append(nonce)
        combined.append(tag)
        combined.append(ct)
        return "v1:" + combined.base64EncodedString()
    }

    static func decrypt(master: Data, token: String) -> Data? {
        guard token.hasPrefix("v1:") else { return nil }
        guard let raw = Data(base64Encoded: String(token.dropFirst(3))), raw.count >= 48 else {
            return nil
        }
        let nonce = raw.subdata(in: 0..<16)
        let tag = raw.subdata(in: 16..<48)
        let ct = raw.subdata(in: 48..<raw.count)
        let macKey = deriveSubkey(master: master, label: "mac:")
        var macInput = Data("v1".utf8)
        macInput.append(nonce)
        macInput.append(ct)
        let expected = hmacSHA256(key: macKey, data: macInput)
        guard constantTimeEqual(tag, expected) else { return nil }
        let encKey = deriveSubkey(master: master, label: "enc:")
        return ctrXor(key: encKey, nonce: nonce, input: ct)
    }
}

enum KeychainProvider {
    private static let service = AppConfig.bundleId
    private static let account = "master-key-v1"
    private static var cachedKey: Data?
    private(set) static var backendName: String = "unknown"

    private static func keychainGet() -> Data? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else {
            return nil
        }
        if data.count == 32 {
            backendName = "keychain"
            return data
        }
        if let text = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
           let decoded = Data(base64Encoded: text), decoded.count == 32 {
            backendName = "keychain"
            return decoded
        }
        return nil
    }

    private static func keychainSet(_ key: Data) -> Bool {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)

        var attrs = query
        attrs[kSecValueData as String] = key
        attrs[kSecAttrLabel as String] = "TOTP Codes Tray Master Key"
        attrs[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(attrs as CFDictionary, nil)
        if status == errSecSuccess {
            backendName = "keychain"
            return true
        }
        return false
    }

    private static func readKeyFile() -> Data? {
        let url = AppPaths.keyFile()
        guard let text = try? String(contentsOf: url, encoding: .ascii)
            .trimmingCharacters(in: .whitespacesAndNewlines),
              let raw = Data(base64Encoded: text), raw.count == 32 else {
            return nil
        }
        backendName = "keyfile"
        return raw
    }

    private static func writeKeyFile(_ key: Data) {
        AppPaths.ensureAppSupportDir()
        let url = AppPaths.keyFile()
        let b64 = Data(key.base64EncodedString().utf8)
        try? AppPaths.writePrivateFile(b64, to: url)
        backendName = "keyfile"
    }

    static func getOrCreateKey(create: Bool = true) -> Data? {
        if let cached = cachedKey {
            return cached
        }
        if let existing = keychainGet() {
            cachedKey = existing
            return existing
        }
        if let fileKey = readKeyFile() {
            cachedKey = fileKey
            return fileKey
        }
        guard create else { return nil }
        // Refuse to generate a brand-new key if an encrypted store already exists.
        if FileManager.default.fileExists(atPath: AppPaths.storeFile().path) {
            return nil
        }

        let newKey = StoreCrypto.randomBytes(count: 32)
        if !keychainSet(newKey) {
            writeKeyFile(newKey)
        }
        cachedKey = newKey
        return newKey
    }
}

enum Store {
    static var unreadableLines: [String] = []
    static var locked: Bool = false
    static var loadError: String?

    static func sanitizeName(_ s: String?) -> String {
        guard let s = s else { return "" }
        return s.replacingOccurrences(of: "\t", with: " ")
            .replacingOccurrences(of: "\r", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespaces)
    }

    static func make(name: String, key: String) -> Account {
        let norm = Totp.normalize(key)
        return Account(name: name, key: norm, secret: Totp.decode(norm))
    }

    static func load() -> [Account] {
        let url = AppPaths.storeFile()
        unreadableLines = []
        locked = false
        loadError = nil
        guard FileManager.default.fileExists(atPath: url.path) else {
            return []
        }
        guard let master = KeychainProvider.getOrCreateKey(create: false) else {
            locked = true
            loadError = "Encryption key unavailable (Keychain may be locked)."
            return []
        }
        guard let content = try? String(contentsOf: url, encoding: .utf8) else {
            loadError = "Could not read accounts.dat."
            return []
        }
        var items: [Account] = []
        for rawLine in content.components(separatedBy: .newlines) {
            if rawLine.isEmpty { continue }
            guard let tab = rawLine.firstIndex(of: "\t"), tab > rawLine.startIndex else {
                unreadableLines.append(rawLine)
                continue
            }
            let prefix = String(rawLine[..<tab])
            let token = String(rawLine[rawLine.index(after: tab)...])
            if let clearData = StoreCrypto.decrypt(master: master, token: token),
               let clear = String(data: clearData, encoding: .utf8) {
                if prefix == "#v2" {
                    guard let sep = clear.firstIndex(of: "\t"), sep > clear.startIndex else {
                        unreadableLines.append(rawLine)
                        continue
                    }
                    let accName = sanitizeName(String(clear[..<sep]))
                    let accKey = String(clear[clear.index(after: sep)...])
                    items.append(make(name: accName, key: accKey))
                } else {
                    items.append(make(name: sanitizeName(prefix), key: clear))
                }
            } else {
                unreadableLines.append(rawLine)
            }
        }
        return items
    }

    static func save(_ accounts: [Account]) throws {
        if locked || loadError != nil {
            throw NSError(
                domain: "TotpStore",
                code: 2,
                userInfo: [NSLocalizedDescriptionKey: loadError ?? "Refusing to overwrite accounts while store is locked."]
            )
        }
        AppPaths.ensureAppSupportDir()
        guard let master = KeychainProvider.getOrCreateKey(create: true) else {
            throw NSError(domain: "TotpStore", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not obtain encryption key"])
        }
        var lines: [String] = []
        lines.reserveCapacity(accounts.count + unreadableLines.count)
        for a in accounts {
            let plain = "\(sanitizeName(a.name))\t\(a.key)"
            let token = StoreCrypto.encrypt(master: master, plaintext: Data(plain.utf8))
            lines.append("#v2\t\(token)\n")
        }
        for bad in unreadableLines {
            lines.append("\(bad)\n")
        }
        let target = AppPaths.storeFile()
        if FileManager.default.fileExists(atPath: target.path),
           let existing = try? Data(contentsOf: target) {
            try? AppPaths.writePrivateFile(existing, to: target.appendingPathExtension("bak"))
        }
        let content = lines.joined()
        try AppPaths.writePrivateFile(Data(content.utf8), to: target)
    }

    static func has(_ accounts: [Account], name: String) -> Bool {
        let low = name.lowercased()
        return accounts.contains { $0.name.lowercased() == low }
    }

    static func saveUndo(account: Account, index: Int, expiresAt: TimeInterval) {
        if locked || loadError != nil { return }
        AppPaths.ensureAppSupportDir()
        guard let master = KeychainProvider.getOrCreateKey(create: true) else { return }
        let plain = "\(expiresAt)\t\(index)\t\(sanitizeName(account.name))\t\(account.key)"
        let token = StoreCrypto.encrypt(master: master, plaintext: Data(plain.utf8))
        try? AppPaths.writePrivateFile(Data(token.utf8), to: AppPaths.undoFile())
    }

    static func loadUndo() -> (account: Account, index: Int, expiresAt: TimeInterval)? {
        let url = AppPaths.undoFile()
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        guard let master = KeychainProvider.getOrCreateKey(create: false) else { return nil }
        guard let token = try? String(contentsOf: url, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              let clearData = StoreCrypto.decrypt(master: master, token: token),
              let clear = String(data: clearData, encoding: .utf8) else {
            clearUndo()
            return nil
        }
        let parts = clear.components(separatedBy: "\t")
        guard parts.count >= 4,
              let exp = TimeInterval(parts[0]),
              let idx = Int(parts[1]) else {
            clearUndo()
            return nil
        }
        if Date().timeIntervalSince1970 >= exp {
            clearUndo()
            return nil
        }
        let name = sanitizeName(parts[2])
        let key = Totp.normalize(parts[3])
        guard !name.isEmpty, Totp.isValid(key) else {
            clearUndo()
            return nil
        }
        return (make(name: name, key: key), idx, exp)
    }

    static func clearUndo() {
        try? FileManager.default.removeItem(at: AppPaths.undoFile())
    }

    static func importLegacyDir(_ accounts: inout [Account], directory: URL) -> Int {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: directory.path, isDirectory: &isDir), isDir.boolValue,
              let names = try? fm.contentsOfDirectory(atPath: directory.path) else {
            return 0
        }
        guard let rx = try? NSRegularExpression(pattern: #"^KEY='([A-Za-z2-7=]+)'"#, options: [.anchorsMatchLines]) else {
            return 0
        }
        var added = 0
        for fname in names.sorted() {
            let fpath = directory.appendingPathComponent(fname)
            var subDir: ObjCBool = false
            let cleanName = sanitizeName(fname)
            guard !cleanName.isEmpty,
                  fm.fileExists(atPath: fpath.path, isDirectory: &subDir), !subDir.boolValue,
                  !has(accounts, name: cleanName),
                  let text = try? String(contentsOf: fpath, encoding: .utf8) else {
                continue
            }
            let ns = text as NSString
            if let m = rx.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)),
               m.numberOfRanges >= 2 {
                let key = ns.substring(with: m.range(at: 1))
                accounts.append(make(name: cleanName, key: key))
                added += 1
            }
        }
        return added
    }
}

// MARK: - Google Authenticator / otpauth Import & Export

final class ImportBatch {
    var ready: [Account] = []
    var duplicates: Int = 0
    var unsupported: Int = 0
    var invalidUrls: Int = 0
    var urlsFound: Int = 0
}

enum OtpImport {
    private static let urlRegex = try! NSRegularExpression(
        pattern: #"otpauth(?:-migration)?://[^\s"'<>]+"#,
        options: [.caseInsensitive]
    )

    static func parseText(_ text: String, existing: [Account]) -> ImportBatch {
        let batch = ImportBatch()
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return batch }

        let ns = text as NSString
        let matches = urlRegex.matches(in: text, range: NSRange(location: 0, length: ns.length))
        batch.urlsFound = matches.count
        guard !matches.isEmpty else { return batch }

        var seen = existing
        for m in matches {
            var url = ns.substring(with: m.range).trimmingCharacters(in: .whitespacesAndNewlines)
            while let last = url.last, ",;)]".contains(last) {
                url.removeLast()
            }
            let low = url.lowercased()
            if low.hasPrefix("otpauth-migration://") {
                if !parseMigrationUrl(url, seen: &seen, batch: batch) {
                    batch.invalidUrls += 1
                }
            } else if low.hasPrefix("otpauth://") {
                if !parseOtpauthUrl(url, seen: &seen, batch: batch) {
                    batch.invalidUrls += 1
                }
            }
        }
        return batch
    }

    private static func sanitizeName(_ s: String?) -> String {
        Store.sanitizeName(s)
    }

    private static func formatName(rawName: String, issuer: String) -> String {
        let n = sanitizeName(rawName)
        let iss = sanitizeName(issuer)
        if !iss.isEmpty && !n.isEmpty {
            if n.lowercased().hasPrefix(iss.lowercased() + ":") || n.lowercased() == iss.lowercased() {
                return n
            }
            return "\(iss): \(n)"
        }
        if !n.isEmpty { return n }
        if !iss.isEmpty { return iss }
        return "Account"
    }

    private static func addCandidate(
        rawName: String,
        issuer: String,
        base32Key: String,
        seen: inout [Account],
        batch: ImportBatch
    ) {
        let key = Totp.normalize(base32Key)
        guard Totp.isValid(key) else {
            batch.invalidUrls += 1
            return
        }
        let name = formatName(rawName: rawName, issuer: issuer)
        if seen.contains(where: { $0.key.lowercased() == key.lowercased() && $0.name.lowercased() == name.lowercased() }) {
            batch.duplicates += 1
            return
        }
        var unique = name
        var suffix = 2
        while Store.has(seen, name: unique) {
            unique = "\(name) (\(suffix))"
            suffix += 1
        }
        let acc = Store.make(name: unique, key: key)
        seen.append(acc)
        batch.ready.append(acc)
    }

    private static func parseQuery(_ query: String) -> [String: String] {
        var result: [String: String] = [:]
        guard !query.isEmpty else { return result }
        let q = query.hasPrefix("?") ? String(query.dropFirst()) : query
        for part in q.split(separator: "&", omittingEmptySubsequences: true) {
            let s = String(part)
            if let eq = s.firstIndex(of: "=") {
                let k = String(s[..<eq]).replacingOccurrences(of: "+", with: " ")
                let v = String(s[s.index(after: eq)...])
                let dk = (k.removingPercentEncoding ?? k).lowercased()
                let dv = v.removingPercentEncoding ?? v
                result[dk] = dv
            } else {
                let k = s.replacingOccurrences(of: "+", with: " ")
                result[(k.removingPercentEncoding ?? k).lowercased()] = ""
            }
        }
        return result
    }

    private static func parseOtpauthUrl(_ urlStr: String, seen: inout [Account], batch: ImportBatch) -> Bool {
        guard let comps = URLComponents(string: urlStr) else { return false }
        guard (comps.host ?? "").lowercased() == "totp" else {
            batch.unsupported += 1
            return true
        }
        let q = parseQuery(comps.percentEncodedQuery ?? "")
        guard let secret = q["secret"], !secret.isEmpty else { return false }
        if let alg = q["algorithm"], !alg.isEmpty, alg.uppercased() != "SHA1" {
            batch.unsupported += 1
            return true
        }
        if let digits = q["digits"], !digits.isEmpty, digits != "6" {
            batch.unsupported += 1
            return true
        }
        if let period = q["period"], !period.isEmpty, period != "30" {
            batch.unsupported += 1
            return true
        }
        var label = comps.path
        if label.hasPrefix("/") { label.removeFirst() }
        let issuer = q["issuer"] ?? ""
        addCandidate(rawName: label, issuer: issuer, base32Key: secret, seen: &seen, batch: batch)
        return true
    }

    private static func parseMigrationUrl(_ urlStr: String, seen: inout [Account], batch: ImportBatch) -> Bool {
        guard let comps = URLComponents(string: urlStr) else { return false }
        let q = parseQuery(comps.percentEncodedQuery ?? "")
        guard let dataStr = q["data"], !dataStr.isEmpty else { return false }
        var b64 = dataStr.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: " ", with: "+")
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let rem = b64.count % 4
        if rem != 0 {
            b64 += String(repeating: "=", count: 4 - rem)
        }
        guard let payload = Data(base64Encoded: b64) else { return false }
        return parseMigrationPayload(payload, seen: &seen, batch: batch)
    }

    private static func readVarint(_ buf: [UInt8], pos: inout Int, limit: Int) -> UInt64? {
        var result: UInt64 = 0
        var shift: UInt64 = 0
        while pos < limit {
            let b = buf[pos]
            pos += 1
            result |= UInt64(b & 0x7F) << shift
            if (b & 0x80) == 0 {
                return result
            }
            shift += 7
            if shift >= 64 { return nil }
        }
        return nil
    }

    private static func readBytes(_ buf: [UInt8], pos: inout Int, limit: Int) -> [UInt8]? {
        guard let len64 = readVarint(buf, pos: &pos, limit: limit),
              len64 <= UInt64(limit - pos) else {
            return nil
        }
        let len = Int(len64)
        let slice = Array(buf[pos..<(pos + len)])
        pos += len
        return slice
    }

    private static func skipField(_ buf: [UInt8], pos: inout Int, wire: UInt64, limit: Int) -> Bool {
        switch wire {
        case 0:
            return readVarint(buf, pos: &pos, limit: limit) != nil
        case 1:
            guard pos + 8 <= limit else { return false }
            pos += 8
            return true
        case 2:
            guard let len64 = readVarint(buf, pos: &pos, limit: limit),
                  len64 <= UInt64(limit - pos) else { return false }
            pos += Int(len64)
            return true
        case 5:
            guard pos + 4 <= limit else { return false }
            pos += 4
            return true
        default:
            return false
        }
    }

    private static func parseMigrationPayload(_ data: Data, seen: inout [Account], batch: ImportBatch) -> Bool {
        let buf = [UInt8](data)
        var pos = 0
        let limit = buf.count
        while pos < limit {
            guard let tag = readVarint(buf, pos: &pos, limit: limit) else { return false }
            let fieldNum = tag >> 3
            let wire = tag & 7
            if fieldNum == 1 && wire == 2 {
                guard let len64 = readVarint(buf, pos: &pos, limit: limit),
                      len64 <= UInt64(limit - pos) else { return false }
                let end = pos + Int(len64)
                if !parseOtpParameters(buf, start: pos, end: end, seen: &seen, batch: batch) {
                    return false
                }
                pos = end
            } else {
                if !skipField(buf, pos: &pos, wire: wire, limit: limit) {
                    return false
                }
            }
        }
        return true
    }

    private static func parseOtpParameters(
        _ buf: [UInt8],
        start: Int,
        end: Int,
        seen: inout [Account],
        batch: ImportBatch
    ) -> Bool {
        var secret: [UInt8] = []
        var name = ""
        var issuer = ""
        var algorithm: UInt64 = 0
        var digits: UInt64 = 0
        var otpType: UInt64 = 0

        var pos = start
        while pos < end {
            guard let tag = readVarint(buf, pos: &pos, limit: end) else { return false }
            let fieldNum = tag >> 3
            let wire = tag & 7
            switch (fieldNum, wire) {
            case (1, 2):
                guard let b = readBytes(buf, pos: &pos, limit: end) else { return false }
                secret = b
            case (2, 2):
                guard let b = readBytes(buf, pos: &pos, limit: end) else { return false }
                name = String(decoding: b, as: UTF8.self)
            case (3, 2):
                guard let b = readBytes(buf, pos: &pos, limit: end) else { return false }
                issuer = String(decoding: b, as: UTF8.self)
            case (4, 0):
                guard let v = readVarint(buf, pos: &pos, limit: end) else { return false }
                algorithm = v
            case (5, 0):
                guard let v = readVarint(buf, pos: &pos, limit: end) else { return false }
                digits = v
            case (6, 0):
                guard let v = readVarint(buf, pos: &pos, limit: end) else { return false }
                otpType = v
            default:
                if !skipField(buf, pos: &pos, wire: wire, limit: end) { return false }
            }
        }

        if (otpType != 0 && otpType != 2) || (algorithm != 0 && algorithm != 1) || (digits != 0 && digits != 1) {
            batch.unsupported += 1
            return true
        }
        if secret.isEmpty {
            batch.invalidUrls += 1
            return true
        }
        addCandidate(rawName: name, issuer: issuer, base32Key: Totp.encode(Data(secret)), seen: &seen, batch: batch)
        return true
    }
}

enum OtpExport {
    private static let unreserved = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
    )

    private static func percentEncode(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: unreserved) ?? s
    }

    private static func splitIssuerAndName(_ fullName: String) -> (issuer: String, name: String) {
        let name = fullName.isEmpty ? "Account" : fullName
        if let idx = name.firstIndex(of: ":"), idx > name.startIndex, idx < name.index(before: name.endIndex) {
            let iss = String(name[..<idx]).trimmingCharacters(in: .whitespaces)
            let lbl = String(name[name.index(after: idx)...]).trimmingCharacters(in: .whitespaces)
            return (iss, lbl)
        }
        return ("", name)
    }

    static func countExportable(_ accounts: [Account]) -> Int {
        accounts.filter { !$0.key.isEmpty && Totp.isValid($0.key) }.count
    }

    static func toOtpauthUrls(_ accounts: [Account]) -> String {
        var lines: [String] = []
        for a in accounts where !a.key.isEmpty && Totp.isValid(a.key) {
            let (issuer, label) = splitIssuerAndName(a.name)
            let pathLabel = issuer.isEmpty ? label : "\(issuer):\(label)"
            var url = "otpauth://totp/\(percentEncode(pathLabel))?secret=\(percentEncode(Totp.normalize(a.key)))"
            if !issuer.isEmpty {
                url += "&issuer=\(percentEncode(issuer))"
            }
            url += "&algorithm=SHA1&digits=6&period=30"
            lines.append(url)
        }
        return lines.joined(separator: "\n")
    }

    private static func writeVarint(_ dst: inout Data, _ value: UInt64) {
        var v = value
        while v >= 0x80 {
            dst.append(UInt8((v & 0x7F) | 0x80))
            v >>= 7
        }
        dst.append(UInt8(v))
    }

    private static func writeVarintField(_ dst: inout Data, field: UInt64, value: UInt64) {
        writeVarint(&dst, (field << 3) | 0)
        writeVarint(&dst, value)
    }

    private static func writeBytesField(_ dst: inout Data, field: UInt64, bytes: Data) {
        writeVarint(&dst, (field << 3) | 2)
        writeVarint(&dst, UInt64(bytes.count))
        dst.append(bytes)
    }

    static func toMigrationUrl(_ accounts: [Account]) -> String {
        var payload = Data()
        var count = 0
        for a in accounts where !a.key.isEmpty && Totp.isValid(a.key) {
            guard let secret = Totp.decode(a.key), !secret.isEmpty else { continue }
            let (issuer, name) = splitIssuerAndName(a.name)
            var entry = Data()
            writeBytesField(&entry, field: 1, bytes: secret)
            if !name.isEmpty {
                writeBytesField(&entry, field: 2, bytes: Data(name.utf8))
            }
            if !issuer.isEmpty {
                writeBytesField(&entry, field: 3, bytes: Data(issuer.utf8))
            }
            writeVarintField(&entry, field: 4, value: 1) // SHA1
            writeVarintField(&entry, field: 5, value: 1) // 6 digits
            writeVarintField(&entry, field: 6, value: 2) // TOTP
            writeBytesField(&payload, field: 1, bytes: entry)
            count += 1
        }
        guard count > 0 else { return "" }
        writeVarintField(&payload, field: 2, value: 1) // version
        writeVarintField(&payload, field: 3, value: 1) // batch_size
        writeVarintField(&payload, field: 4, value: 0) // batch_index
        writeVarintField(&payload, field: 5, value: UInt64.random(in: 1...UInt64(Int32.max)))
        let b64 = payload.base64EncodedString()
        return "otpauth-migration://offline?data=\(percentEncode(b64))"
    }
}

// MARK: - Shortcut Spec

struct ShortcutSpec: Equatable {
    var ctrl: Bool = false
    var alt: Bool = false
    var shift: Bool = false
    var cmd: Bool = false
    var key: String = ""

    var isValid: Bool {
        guard !key.isEmpty else { return false }
        if ctrl || alt || shift || cmd { return true }
        if key.uppercased().hasPrefix("F"), let n = Int(key.dropFirst()), (1...20).contains(n) {
            return true
        }
        return false
    }

    static func parse(_ text: String) -> ShortcutSpec {
        var spec = ShortcutSpec()
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return spec }
        for raw in trimmed.split(separator: "+") {
            let p = raw.trimmingCharacters(in: .whitespaces)
            guard !p.isEmpty else { continue }
            let up = p.uppercased()
            switch up {
            case "CTRL", "CONTROL":
                spec.ctrl = true
            case "ALT", "OPTION", "OPT":
                spec.alt = true
            case "SHIFT":
                spec.shift = true
            case "CMD", "COMMAND", "SUPER", "WIN", "WINDOWS", "META":
                spec.cmd = true
            default:
                if p.count == 1 {
                    spec.key = up
                } else if up.hasPrefix("F"), let n = Int(up.dropFirst()), (1...20).contains(n) {
                    spec.key = "F\(n)"
                } else {
                    spec.key = normalizeNamedKey(up)
                }
            }
        }
        return spec
    }

    private static func normalizeNamedKey(_ up: String) -> String {
        switch up {
        case "RETURN", "ENTER": return "Return"
        case "SPACE": return "Space"
        case "TAB": return "Tab"
        case "ESCAPE", "ESC": return "Escape"
        case "GRAVE", "`": return "`"
        case "MINUS", "-": return "-"
        case "EQUAL", "=": return "="
        case "BRACKETLEFT", "[": return "["
        case "BRACKETRIGHT", "]": return "]"
        case "BACKSLASH", "\\": return "\\"
        case "SEMICOLON", ";": return ";"
        case "APOSTROPHE", "'": return "'"
        case "COMMA", ",": return ","
        case "PERIOD", ".": return "."
        case "SLASH", "/": return "/"
        default: return up
        }
    }

    func toString() -> String {
        guard isValid else { return "" }
        var parts: [String] = []
        if ctrl { parts.append("Ctrl") }
        if alt { parts.append("Opt") }
        if shift { parts.append("Shift") }
        if cmd { parts.append("Cmd") }
        parts.append(key)
        return parts.joined(separator: "+")
    }

    func display() -> String {
        guard isValid else { return "(disabled)" }
        var parts: [String] = []
        if ctrl { parts.append("⌃") }
        if alt { parts.append("⌥") }
        if shift { parts.append("⇧") }
        if cmd { parts.append("⌘") }
        parts.append(key)
        return parts.joined(separator: " + ")
    }

    func menuCompact() -> String {
        guard isValid else { return "" }
        var s = ""
        if ctrl { s += "⌃" }
        if alt { s += "⌥" }
        if shift { s += "⇧" }
        if cmd { s += "⌘" }
        s += key
        return s
    }
}

// MARK: - GitHub Auto-Updater

struct UpdateInfo {
    let remoteVersion: [Int]
    let tag: String
    let downloadURL: URL
    let checksumsURL: URL?
    let fileName: String
    let sizeBytes: Int64
    let releaseNotes: String
    let sourceLabel: String
    let isDmg: Bool
}

private final class SafeRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        if let url = request.url, Updater.isAllowedURL(url) {
            completionHandler(request)
        } else {
            completionHandler(nil)
        }
    }
}

enum Updater {
    static let latestReleaseAPI = "https://api.github.com/repos/\(AppConfig.repoOwner)/\(AppConfig.repoName)/releases/latest"
    static let recentReleasesAPI = "https://api.github.com/repos/\(AppConfig.repoOwner)/\(AppConfig.repoName)/releases?per_page=10"
    private static let userAgent = "TOTP-Codes-Tray-macOS-Updater"
    private static let allowedHosts: Set<String> = [
        "github.com",
        "api.github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    ]

    static func isAllowedURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == "https",
              let host = url.host?.lowercased() else {
            return false
        }
        return allowedHosts.contains(host)
    }

    static func sha256Hex(of fileURL: URL) throws -> String {
        let data = try Data(contentsOf: fileURL)
        var digest = [UInt8](repeating: 0, count: Int(CC_SHA256_DIGEST_LENGTH))
        data.withUnsafeBytes { buf in
            _ = CC_SHA256(buf.baseAddress, CC_LONG(buf.count), &digest)
        }
        return digest.map { String(format: "%02x", $0) }.joined()
    }

    static func findExpectedSHA256(in sumsText: String, fileName: String) -> String? {
        let target = (fileName as NSString).lastPathComponent.lowercased()
        for raw in sumsText.components(separatedBy: .newlines) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            guard !line.isEmpty else { continue }
            let parts = line.split(maxSplits: 1, whereSeparator: { $0 == " " || $0 == "\t" })
            guard parts.count == 2 else { continue }
            let hash = String(parts[0]).lowercased()
            guard hash.count == 64, hash.allSatisfy({ $0.isHexDigit }) else { continue }
            var listed = String(parts[1]).trimmingCharacters(in: .whitespaces)
            if listed.hasPrefix("*") { listed.removeFirst() }
            if (listed as NSString).lastPathComponent.lowercased() == target {
                return hash
            }
        }
        return nil
    }

    static func parseVersion(_ text: String?) -> [Int]? {
        guard var s = text?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty else {
            return nil
        }
        if s.lowercased().hasPrefix("v") {
            s = String(s.dropFirst()).trimmingCharacters(in: .whitespaces)
        }
        guard let rx = try? NSRegularExpression(pattern: #"^(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?"#),
              let m = rx.firstMatch(in: s, range: NSRange(location: 0, length: (s as NSString).length)) else {
            return nil
        }
        let ns = s as NSString
        return (1...4).map { idx in
            let r = m.range(at: idx)
            guard r.location != NSNotFound, let v = Int(ns.substring(with: r)) else { return 0 }
            return v
        }
    }

    static func currentVersion() -> [Int] {
        parseVersion(AppConfig.appVersion) ?? [1, 0, 0, 0]
    }

    static func isNewer(_ remote: [Int], than current: [Int]) -> Bool {
        let n = max(remote.count, current.count)
        for i in 0..<n {
            let r = i < remote.count ? remote[i] : 0
            let c = i < current.count ? current[i] : 0
            if r != c { return r > c }
        }
        return false
    }

    static func formatVersion(_ ver: [Int]?) -> String {
        guard let ver = ver, ver.count >= 2 else { return "v1.0.0" }
        let p = ver.count >= 3 ? ver[2] : 0
        if ver.count >= 4 && ver[3] > 0 {
            return "v\(ver[0]).\(ver[1]).\(p).\(ver[3])"
        }
        return "v\(ver[0]).\(ver[1]).\(p)"
    }

    static func formatSize(_ bytes: Int64) -> String {
        guard bytes > 0 else { return "" }
        let mb = Double(bytes) / (1024.0 * 1024.0)
        if mb >= 1.0 { return String(format: "%.1f MB", mb) }
        return String(format: "%.0f KB", max(1.0, Double(bytes) / 1024.0))
    }

    private static func parseReleaseDict(_ dict: [String: Any]) -> UpdateInfo? {
        if let draft = dict["draft"] as? Bool, draft { return nil }
        if let pre = dict["prerelease"] as? Bool, pre { return nil }
        let tag = (dict["tag_name"] as? String) ?? ""
        guard let ver = parseVersion(tag) else { return nil }
        let notes = ((dict["body"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard let assets = dict["assets"] as? [[String: Any]] else { return nil }

        // Prefer .dmg asset, fallback to macOS .zip asset; also locate SHA256SUMS.txt
        var checksumsURL: URL?
        var dmgInfo: UpdateInfo?
        var fallbackZip: UpdateInfo?
        for asset in assets {
            let rawName = (asset["name"] as? String) ?? ""
            let name = (rawName as NSString).lastPathComponent
            let urlStr = (asset["browser_download_url"] as? String) ?? ""
            let size = (asset["size"] as? NSNumber)?.int64Value ?? 0
            guard let url = URL(string: urlStr), isAllowedURL(url) else { continue }
            let low = name.lowercased()
            if low == "sha256sums.txt" {
                checksumsURL = url
            }
        }
        for asset in assets {
            let rawName = (asset["name"] as? String) ?? ""
            let name = (rawName as NSString).lastPathComponent
            let urlStr = (asset["browser_download_url"] as? String) ?? ""
            let size = (asset["size"] as? NSNumber)?.int64Value ?? 0
            guard let url = URL(string: urlStr), isAllowedURL(url) else { continue }
            let low = name.lowercased()
            if dmgInfo == nil && low.hasSuffix(".dmg") {
                dmgInfo = UpdateInfo(
                    remoteVersion: ver,
                    tag: tag.isEmpty ? formatVersion(ver) : tag,
                    downloadURL: url,
                    checksumsURL: checksumsURL,
                    fileName: name,
                    sizeBytes: size,
                    releaseNotes: notes,
                    sourceLabel: "GitHub Releases",
                    isDmg: true
                )
            } else if fallbackZip == nil && low.hasSuffix(".zip") && (low.contains("mac") || low.contains("darwin") || low.contains("osx")) {
                fallbackZip = UpdateInfo(
                    remoteVersion: ver,
                    tag: tag.isEmpty ? formatVersion(ver) : tag,
                    downloadURL: url,
                    checksumsURL: checksumsURL,
                    fileName: name,
                    sizeBytes: size,
                    releaseNotes: notes,
                    sourceLabel: "GitHub Releases",
                    isDmg: false
                )
            }
        }
        return dmgInfo ?? fallbackZip
    }

    private static func fetchJSON(urlString: String, timeout: TimeInterval = 12) throws -> (status: Int, data: Data) {
        guard let url = URL(string: urlString) else {
            throw NSError(domain: "TotpUpdater", code: -1, userInfo: [NSLocalizedDescriptionKey: "Invalid URL"])
        }
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        req.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")

        let sem = DispatchSemaphore(value: 0)
        var outData = Data()
        var outStatus = 0
        var outError: Error?

        let session = URLSession(configuration: .ephemeral, delegate: SafeRedirectDelegate(), delegateQueue: nil)
        let task = session.dataTask(with: req) { data, resp, err in
            outError = err
            if let http = resp as? HTTPURLResponse {
                outStatus = http.statusCode
            }
            if let data = data { outData = data }
            sem.signal()
            session.finishTasksAndInvalidate()
        }
        task.resume()
        _ = sem.wait(timeout: .now() + timeout + 2)
        if let err = outError { throw err }
        return (outStatus, outData)
    }

    static func checkForUpdate() throws -> UpdateInfo? {
        let current = currentVersion()

        let latest = try fetchJSON(urlString: latestReleaseAPI)
        if latest.status == 200,
           let obj = try? JSONSerialization.jsonObject(with: latest.data) as? [String: Any],
           let rel = parseReleaseDict(obj) {
            return isNewer(rel.remoteVersion, than: current) ? rel : nil
        }

        // Scan recent releases if /releases/latest didn't contain a macOS asset
        let recent = try fetchJSON(urlString: recentReleasesAPI)
        if recent.status == 404 { return nil }
        guard recent.status == 200 else {
            throw NSError(
                domain: "TotpUpdater",
                code: recent.status,
                userInfo: [NSLocalizedDescriptionKey: "GitHub API returned HTTP \(recent.status)"]
            )
        }
        guard let arr = try? JSONSerialization.jsonObject(with: recent.data) as? [[String: Any]] else {
            return nil
        }
        var best: UpdateInfo?
        for item in arr {
            guard let rel = parseReleaseDict(item), isNewer(rel.remoteVersion, than: current) else { continue }
            if best == nil || isNewer(rel.remoteVersion, than: best!.remoteVersion) {
                best = rel
            }
        }
        return best
    }

    static func download(
        _ info: UpdateInfo,
        to destURL: URL,
        onProgress: @escaping (Int64, Int64) -> Void,
        isCancelled: @escaping () -> Bool,
        completion: @escaping (Result<URL, Error>) -> Void
    ) {
        guard isAllowedURL(info.downloadURL) else {
            completion(.failure(NSError(domain: "TotpUpdater", code: 2, userInfo: [NSLocalizedDescriptionKey: "Refusing untrusted update URL."])))
            return
        }
        guard let sumsURL = info.checksumsURL, isAllowedURL(sumsURL) else {
            completion(.failure(NSError(domain: "TotpUpdater", code: 10, userInfo: [NSLocalizedDescriptionKey: "Release is missing SHA256SUMS.txt; refusing unverified update."])))
            return
        }

        // Fetch SHA256SUMS.txt first so we can verify integrity before mounting or replacing the app.
        let expectedSHA: String
        do {
            let sumsResp = try fetchJSON(urlString: sumsURL.absoluteString, timeout: 12)
            guard sumsResp.status == 200,
                  let sumsText = String(data: sumsResp.data, encoding: .utf8),
                  let found = findExpectedSHA256(in: sumsText, fileName: info.fileName) else {
                completion(.failure(NSError(domain: "TotpUpdater", code: 11, userInfo: [NSLocalizedDescriptionKey: "SHA256SUMS.txt does not contain a checksum for \(info.fileName)."])))
                return
            }
            expectedSHA = found
        } catch {
            completion(.failure(error))
            return
        }

        final class DownloadDelegate: NSObject, URLSessionDownloadDelegate {
            let destURL: URL
            let expectedSize: Int64
            let expectedSHA: String
            let onProgress: (Int64, Int64) -> Void
            let isCancelled: () -> Bool
            let completion: (Result<URL, Error>) -> Void
            var finished = false

            init(
                destURL: URL,
                expectedSize: Int64,
                expectedSHA: String,
                onProgress: @escaping (Int64, Int64) -> Void,
                isCancelled: @escaping () -> Bool,
                completion: @escaping (Result<URL, Error>) -> Void
            ) {
                self.destURL = destURL
                self.expectedSize = expectedSize
                self.expectedSHA = expectedSHA
                self.onProgress = onProgress
                self.isCancelled = isCancelled
                self.completion = completion
            }

            func urlSession(
                _ session: URLSession,
                task: URLSessionTask,
                willPerformHTTPRedirection response: HTTPURLResponse,
                newRequest request: URLRequest,
                completionHandler: @escaping (URLRequest?) -> Void
            ) {
                if let url = request.url, Updater.isAllowedURL(url) {
                    completionHandler(request)
                } else {
                    completionHandler(nil)
                }
            }

            func urlSession(
                _ session: URLSession,
                downloadTask: URLSessionDownloadTask,
                didWriteData bytesWritten: Int64,
                totalBytesWritten: Int64,
                totalBytesExpectedToWrite: Int64
            ) {
                if isCancelled() {
                    downloadTask.cancel()
                    return
                }
                let total = totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : expectedSize
                onProgress(totalBytesWritten, total)
            }

            func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
                guard !finished else { return }
                finished = true
                do {
                    let fm = FileManager.default
                    let actual = try Updater.sha256Hex(of: location)
                    guard StoreCrypto.constantTimeEqual(Data(actual.utf8), Data(expectedSHA.utf8)) else {
                        throw NSError(domain: "TotpUpdater", code: 12, userInfo: [NSLocalizedDescriptionKey: "SHA-256 checksum verification failed for downloaded update."])
                    }
                    if fm.fileExists(atPath: destURL.path) {
                        try fm.removeItem(at: destURL)
                    }
                    try fm.moveItem(at: location, to: destURL)
                    try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destURL.path)
                    completion(.success(destURL))
                } catch {
                    completion(.failure(error))
                }
                session.finishTasksAndInvalidate()
            }

            func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
                guard !finished, let error = error else { return }
                finished = true
                completion(.failure(error))
                session.finishTasksAndInvalidate()
            }
        }

        let delegate = DownloadDelegate(
            destURL: destURL,
            expectedSize: info.sizeBytes,
            expectedSHA: expectedSHA,
            onProgress: onProgress,
            isCancelled: isCancelled,
            completion: completion
        )
        let config = URLSessionConfiguration.ephemeral
        config.httpAdditionalHeaders = ["User-Agent": userAgent]
        let session = URLSession(configuration: config, delegate: delegate, delegateQueue: nil)
        session.downloadTask(with: info.downloadURL).resume()
    }

    static func installAndRelaunch(archiveURL: URL, isDmg: Bool) throws {
        guard let targetBundle = AppPaths.appBundleURL() else {
            throw NSError(
                domain: "TotpUpdater",
                code: 3,
                userInfo: [NSLocalizedDescriptionKey: "Cannot auto-update when running outside a .app bundle."]
            )
        }
        let parentDir = targetBundle.deletingLastPathComponent()
        guard FileManager.default.isWritableFile(atPath: parentDir.path) else {
            throw NSError(
                domain: "TotpUpdater",
                code: 4,
                userInfo: [NSLocalizedDescriptionKey: "Cannot write to \(parentDir.path). Download the new DMG from GitHub Releases."]
            )
        }

        let fm = FileManager.default
        let workDir = fm.temporaryDirectory.appendingPathComponent("totp-update-\(UUID().uuidString)", isDirectory: true)
        try fm.createDirectory(at: workDir, withIntermediateDirectories: true)

        var mountedPath: String?
        let stagedApp = workDir.appendingPathComponent("\(AppConfig.appName).app", isDirectory: true)

        do {
            if isDmg {
                let mnt = workDir.appendingPathComponent("mnt", isDirectory: true)
                try fm.createDirectory(at: mnt, withIntermediateDirectories: true)
                let attach = runProcess("/usr/bin/hdiutil", ["attach", "-nobrowse", "-readonly", "-mountpoint", mnt.path, archiveURL.path])
                guard attach == 0 else {
                    throw NSError(domain: "TotpUpdater", code: 5, userInfo: [NSLocalizedDescriptionKey: "Failed to mount update DMG."])
                }
                mountedPath = mnt.path
                guard let srcApp = findAppBundle(in: mnt) else {
                    throw NSError(domain: "TotpUpdater", code: 6, userInfo: [NSLocalizedDescriptionKey: "No .app bundle found inside update DMG."])
                }
                let cp = runProcess("/usr/bin/ditto", [srcApp.path, stagedApp.path])
                guard cp == 0 else {
                    throw NSError(domain: "TotpUpdater", code: 7, userInfo: [NSLocalizedDescriptionKey: "Failed to copy app from DMG."])
                }
                _ = runProcess("/usr/bin/hdiutil", ["detach", mnt.path, "-quiet"])
                mountedPath = nil
            } else {
                let unpack = workDir.appendingPathComponent("unpack", isDirectory: true)
                try fm.createDirectory(at: unpack, withIntermediateDirectories: true)
                let uz = runProcess("/usr/bin/ditto", ["-xk", archiveURL.path, unpack.path])
                guard uz == 0, let srcApp = findAppBundle(in: unpack) else {
                    throw NSError(domain: "TotpUpdater", code: 8, userInfo: [NSLocalizedDescriptionKey: "Failed to extract update ZIP."])
                }
                let cp = runProcess("/usr/bin/ditto", [srcApp.path, stagedApp.path])
                guard cp == 0 else {
                    throw NSError(domain: "TotpUpdater", code: 9, userInfo: [NSLocalizedDescriptionKey: "Failed to stage updated app."])
                }
            }
            _ = runProcess("/usr/bin/xattr", ["-dr", "com.apple.quarantine", stagedApp.path])
        } catch {
            if let mnt = mountedPath {
                _ = runProcess("/usr/bin/hdiutil", ["detach", mnt, "-force", "-quiet"])
            }
            try? fm.removeItem(at: workDir)
            throw error
        }

        // Replace bundle after this process exits, then relaunch it
        let pid = ProcessInfo.processInfo.processIdentifier
        let targetPath = targetBundle.path.replacingOccurrences(of: "'", with: "'\\''")
        let stagedPath = stagedApp.path.replacingOccurrences(of: "'", with: "'\\''")
        let workPath = workDir.path.replacingOccurrences(of: "'", with: "'\\''")
        let archivePath = archiveURL.deletingLastPathComponent().path.replacingOccurrences(of: "'", with: "'\\''")

        let script = """
        #!/bin/sh
        while kill -0 \(pid) 2>/dev/null; do sleep 0.1; done
        rm -rf '\(targetPath).bak'
        if mv '\(targetPath)' '\(targetPath).bak'; then
          if ditto '\(stagedPath)' '\(targetPath)'; then
            xattr -dr com.apple.quarantine '\(targetPath)' 2>/dev/null || true
            rm -rf '\(targetPath).bak'
          else
            mv '\(targetPath).bak' '\(targetPath)'
          fi
        fi
        rm -rf '\(workPath)' '\(archivePath)'
        open -n '\(targetPath)'
        """
        let scriptURL = fm.temporaryDirectory.appendingPathComponent("totp-updater-\(UUID().uuidString).sh")
        try script.write(to: scriptURL, atomically: true, encoding: .utf8)
        try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: scriptURL.path)

        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = [scriptURL.path]
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try p.run()
    }

    private static func findAppBundle(in dir: URL) -> URL? {
        guard let items = try? FileManager.default.contentsOfDirectory(
            at: dir,
            includingPropertiesForKeys: nil,
            options: [.skipsHiddenFiles]
        ) else { return nil }
        return items.first { $0.pathExtension.lowercased() == "app" }
    }

    @discardableResult
    private static func runProcess(_ path: String, _ args: [String]) -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do {
            try p.run()
            p.waitUntilExit()
            return p.terminationStatus
        } catch {
            return -1
        }
    }
}
