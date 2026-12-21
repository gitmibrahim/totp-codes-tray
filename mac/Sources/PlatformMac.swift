// PlatformMac.swift - macOS native integration helpers (zero external dependencies)
//
// - Single-instance Unix domain socket IPC (--show / --toggle)
// - Frontmost app focus save/restore
// - Global hotkey via Carbon RegisterEventHotKey (works without Accessibility permission!)
// - Hardware-accelerated QR code scanner via Vision + CoreImage (+ glare-resistant retries)
// - Screen region QR snip via built-in /usr/sbin/screencapture
// - Live webcam preview & QR scanning via AVFoundation

import AVFoundation
import AppKit
import Carbon.HIToolbox
import CoreImage
import Darwin
import Foundation
import Vision

// MARK: - Clipboard Helper

enum Clipboard {
    static func copyText(_ text: String) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
    }

    static func readText() -> String? {
        NSPasteboard.general.string(forType: .string)
    }

    static func readImage() -> NSImage? {
        let pb = NSPasteboard.general
        if let imgs = pb.readObjects(forClasses: [NSImage.self], options: nil) as? [NSImage],
           let img = imgs.first {
            return img
        }
        if let data = pb.data(forType: .png) ?? pb.data(forType: .tiff),
           let img = NSImage(data: data) {
            return img
        }
        return nil
    }
}

// MARK: - Frontmost App Focus Save / Restore

enum FocusTracker {
    private static var previousApp: NSRunningApplication?

    static func capture() {
        let myPid = ProcessInfo.processInfo.processIdentifier
        if let front = NSWorkspace.shared.frontmostApplication,
           front.processIdentifier != myPid {
            previousApp = front
        }
    }

    static func restore() {
        guard let target = previousApp else { return }
        previousApp = nil
        if target.isTerminated { return }
        if #available(macOS 14.0, *) {
            target.activate()
        } else {
            target.activate(options: [.activateIgnoringOtherApps])
        }
    }

    static func clear() {
        previousApp = nil
    }
}

// MARK: - Single Instance Unix Socket IPC

enum SingleInstanceIPC {
    static func send(_ command: String) -> Bool {
        let path = AppPaths.runtimeSocket()
        guard FileManager.default.fileExists(atPath: path) else { return false }
        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { Darwin.close(fd) }

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(path.utf8)
        let maxLen = MemoryLayout.size(ofValue: addr.sun_path)
        guard pathBytes.count < maxLen else { return false }
        withUnsafeMutableBytes(of: &addr.sun_path) { buf in
            for i in 0..<pathBytes.count {
                buf[i] = pathBytes[i]
            }
            buf[pathBytes.count] = 0
        }

        let len = socklen_t(MemoryLayout<sockaddr_un>.size)
        let rc = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sptr in
                Darwin.connect(fd, sptr, len)
            }
        }
        guard rc == 0 else { return false }

        let data = Array(command.utf8)
        let sent = data.withUnsafeBytes { buf in
            Darwin.write(fd, buf.baseAddress, buf.count)
        }
        return sent == data.count
    }
}

final class SingleInstanceServer {
    private let socketPath: String
    private let onCommand: (String) -> Void
    private var listenFD: Int32 = -1
    private var running = false
    private var thread: Thread?

    init(onCommand: @escaping (String) -> Void) {
        self.socketPath = AppPaths.runtimeSocket()
        self.onCommand = onCommand
    }

    func tryAcquire() -> Bool {
        AppPaths.ensureAppSupportDir()
        if FileManager.default.fileExists(atPath: socketPath) {
            if SingleInstanceIPC.send("PING") {
                return false
            }
            Darwin.unlink(socketPath)
        }

        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(socketPath.utf8)
        let maxLen = MemoryLayout.size(ofValue: addr.sun_path)
        guard pathBytes.count < maxLen else {
            Darwin.close(fd)
            return false
        }
        withUnsafeMutableBytes(of: &addr.sun_path) { buf in
            for i in 0..<pathBytes.count {
                buf[i] = pathBytes[i]
            }
            buf[pathBytes.count] = 0
        }

        let len = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bound = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sptr in
                Darwin.bind(fd, sptr, len)
            }
        }
        guard bound == 0 else {
            Darwin.close(fd)
            return false
        }
        Darwin.chmod(socketPath, 0o600)
        guard Darwin.listen(fd, 5) == 0 else {
            Darwin.close(fd)
            Darwin.unlink(socketPath)
            return false
        }

        listenFD = fd
        running = true
        let t = Thread { [weak self] in
            self?.loop()
        }
        t.name = "TotpSingleInstanceIPC"
        t.start()
        thread = t
        return true
    }

    private func loop() {
        var buf = [UInt8](repeating: 0, count: 64)
        while running && listenFD >= 0 {
            var pfd = pollfd(fd: listenFD, events: Int16(POLLIN), revents: 0)
            let pr = Darwin.poll(&pfd, 1, 250)
            if pr <= 0 { continue }
            let client = Darwin.accept(listenFD, nil, nil)
            if client < 0 { continue }
            let n = Darwin.read(client, &buf, buf.count)
            Darwin.close(client)
            if n > 0 {
                let cmd = String(decoding: buf[0..<n], as: UTF8.self)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                    .uppercased()
                if cmd == "SHOW" || cmd == "TOGGLE" {
                    let cb = onCommand
                    DispatchQueue.main.async {
                        cb(cmd)
                    }
                }
            }
        }
    }

    func close() {
        running = false
        if listenFD >= 0 {
            let fd = listenFD
            listenFD = -1
            Darwin.close(fd)
        }
        Darwin.unlink(socketPath)
    }

    deinit {
        close()
    }
}

// MARK: - Key Mapping (Carbon HIToolbox)

enum MacKeyCodes {
    static let nameToCode: [String: UInt32] = [
        "A": UInt32(kVK_ANSI_A), "B": UInt32(kVK_ANSI_B), "C": UInt32(kVK_ANSI_C),
        "D": UInt32(kVK_ANSI_D), "E": UInt32(kVK_ANSI_E), "F": UInt32(kVK_ANSI_F),
        "G": UInt32(kVK_ANSI_G), "H": UInt32(kVK_ANSI_H), "I": UInt32(kVK_ANSI_I),
        "J": UInt32(kVK_ANSI_J), "K": UInt32(kVK_ANSI_K), "L": UInt32(kVK_ANSI_L),
        "M": UInt32(kVK_ANSI_M), "N": UInt32(kVK_ANSI_N), "O": UInt32(kVK_ANSI_O),
        "P": UInt32(kVK_ANSI_P), "Q": UInt32(kVK_ANSI_Q), "R": UInt32(kVK_ANSI_R),
        "S": UInt32(kVK_ANSI_S), "T": UInt32(kVK_ANSI_T), "U": UInt32(kVK_ANSI_U),
        "V": UInt32(kVK_ANSI_V), "W": UInt32(kVK_ANSI_W), "X": UInt32(kVK_ANSI_X),
        "Y": UInt32(kVK_ANSI_Y), "Z": UInt32(kVK_ANSI_Z),
        "0": UInt32(kVK_ANSI_0), "1": UInt32(kVK_ANSI_1), "2": UInt32(kVK_ANSI_2),
        "3": UInt32(kVK_ANSI_3), "4": UInt32(kVK_ANSI_4), "5": UInt32(kVK_ANSI_5),
        "6": UInt32(kVK_ANSI_6), "7": UInt32(kVK_ANSI_7), "8": UInt32(kVK_ANSI_8),
        "9": UInt32(kVK_ANSI_9),
        "F1": UInt32(kVK_F1), "F2": UInt32(kVK_F2), "F3": UInt32(kVK_F3),
        "F4": UInt32(kVK_F4), "F5": UInt32(kVK_F5), "F6": UInt32(kVK_F6),
        "F7": UInt32(kVK_F7), "F8": UInt32(kVK_F8), "F9": UInt32(kVK_F9),
        "F10": UInt32(kVK_F10), "F11": UInt32(kVK_F11), "F12": UInt32(kVK_F12),
        "F13": UInt32(kVK_F13), "F14": UInt32(kVK_F14), "F15": UInt32(kVK_F15),
        "F16": UInt32(kVK_F16), "F17": UInt32(kVK_F17), "F18": UInt32(kVK_F18),
        "F19": UInt32(kVK_F19), "F20": UInt32(kVK_F20),
        "RETURN": UInt32(kVK_Return),
        "SPACE": UInt32(kVK_Space),
        "TAB": UInt32(kVK_Tab),
        "ESCAPE": UInt32(kVK_Escape),
        "`": UInt32(kVK_ANSI_Grave),
        "-": UInt32(kVK_ANSI_Minus),
        "=": UInt32(kVK_ANSI_Equal),
        "[": UInt32(kVK_ANSI_LeftBracket),
        "]": UInt32(kVK_ANSI_RightBracket),
        "\\": UInt32(kVK_ANSI_Backslash),
        ";": UInt32(kVK_ANSI_Semicolon),
        "'": UInt32(kVK_ANSI_Quote),
        ",": UInt32(kVK_ANSI_Comma),
        ".": UInt32(kVK_ANSI_Period),
        "/": UInt32(kVK_ANSI_Slash),
    ]

    static let codeToName: [UInt16: String] = {
        var map: [UInt16: String] = [:]
        for (name, code) in nameToCode {
            let display: String
            switch name {
            case "RETURN": display = "Return"
            case "SPACE": display = "Space"
            case "TAB": display = "Tab"
            case "ESCAPE": display = "Escape"
            default: display = name
            }
            map[UInt16(code)] = display
        }
        return map
    }()

    static func keyCode(for specKey: String) -> UInt32? {
        nameToCode[specKey.uppercased()]
    }

    static func keyName(for keyCode: UInt16) -> String? {
        codeToName[keyCode]
    }

    static func carbonModifiers(for spec: ShortcutSpec) -> UInt32 {
        var mods: UInt32 = 0
        if spec.ctrl { mods |= UInt32(controlKey) }
        if spec.alt { mods |= UInt32(optionKey) }
        if spec.shift { mods |= UInt32(shiftKey) }
        if spec.cmd { mods |= UInt32(cmdKey) }
        return mods
    }
}

// MARK: - Global Hotkey Manager (Carbon — no Accessibility permission needed)

private func totpHotKeyCallback(
    _ nextHandler: EventHandlerCallRef?,
    _ event: EventRef?,
    _ userData: UnsafeMutableRawPointer?
) -> OSStatus {
    guard let userData = userData else { return OSStatus(eventNotHandledErr) }
    let manager = Unmanaged<HotKeyManager>.fromOpaque(userData).takeUnretainedValue()
    manager.handleEvent()
    return noErr
}

final class HotKeyManager {
    private let onHotkey: () -> Void
    private var eventHandler: EventHandlerRef?
    private var hotKeyRef: EventHotKeyRef?
    private var paused = false
    private(set) var currentSpec = ShortcutSpec()
    private(set) var registered = false

    private static let signature: OSType = {
        let chars = Array("TOTP".utf8)
        return (OSType(chars[0]) << 24) | (OSType(chars[1]) << 16) | (OSType(chars[2]) << 8) | OSType(chars[3])
    }()

    init(onHotkey: @escaping () -> Void) {
        self.onHotkey = onHotkey
        installHandler()
    }

    private func installHandler() {
        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(
            GetApplicationEventTarget(),
            totpHotKeyCallback,
            1,
            &eventType,
            selfPtr,
            &eventHandler
        )
    }

    fileprivate func handleEvent() {
        guard !paused else { return }
        let cb = onHotkey
        DispatchQueue.main.async {
            cb()
        }
    }

    func pause() { paused = true }
    func resume() { paused = false }

    @discardableResult
    func apply(_ spec: ShortcutSpec) -> Bool {
        unregister()
        currentSpec = spec
        guard spec.isValid, let keyCode = MacKeyCodes.keyCode(for: spec.key) else {
            return false
        }
        let mods = MacKeyCodes.carbonModifiers(for: spec)
        let hotKeyID = EventHotKeyID(signature: Self.signature, id: 1)
        let status = RegisterEventHotKey(
            keyCode,
            mods,
            hotKeyID,
            GetApplicationEventTarget(),
            0,
            &hotKeyRef
        )
        registered = (status == noErr)
        return registered
    }

    func unregister() {
        if let ref = hotKeyRef {
            UnregisterEventHotKey(ref)
            hotKeyRef = nil
        }
        registered = false
    }

    deinit {
        unregister()
        if let handler = eventHandler {
            RemoveEventHandler(handler)
            eventHandler = nil
        }
    }
}

// MARK: - QR Code Scanner (Vision + CoreImage + Glare-resistant fallback)

enum QrScanner {
    private static let ciContext = CIContext(options: [.useSoftwareRenderer: false])
    private static let qrDetector: CIDetector? = CIDetector(
        ofType: CIDetectorTypeQRCode,
        context: ciContext,
        options: [CIDetectorAccuracy: CIDetectorAccuracyHigh]
    )

    static func decode(fileURL: URL) -> String? {
        guard let img = NSImage(contentsOf: fileURL) else { return nil }
        return decode(image: img)
    }

    static func decode(image: NSImage) -> String? {
        var rect = CGRect(origin: .zero, size: image.size)
        guard let cg = image.cgImage(forProposedRect: &rect, context: nil, hints: nil) else {
            return nil
        }
        return decode(cgImage: cg)
    }

    static func decode(cgImage: CGImage) -> String? {
        if let v = detectWithVision(cgImage: cgImage) {
            return v
        }
        let ci = CIImage(cgImage: cgImage)
        if let c = detectWithCoreImage(ciImage: ci) {
            return c
        }
        // Glare-resistant retry: boosted contrast grayscale
        if let enhanced = enhanceContrast(ciImage: ci) {
            if let v = detectWithVision(ciImage: enhanced) {
                return v
            }
            if let c = detectWithCoreImage(ciImage: enhanced) {
                return c
            }
        }
        // Retry inverted (for white-on-black QR codes)
        if let inv = invert(ciImage: ci) {
            if let v = detectWithVision(ciImage: inv) {
                return v
            }
            if let c = detectWithCoreImage(ciImage: inv) {
                return c
            }
        }
        return nil
    }

    static func decode(pixelBuffer: CVPixelBuffer) -> String? {
        let req = VNDetectBarcodesRequest()
        req.symbologies = [.qr]
        let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, options: [:])
        if (try? handler.perform([req])) != nil,
           let payload = firstQRPayload(from: req.results) {
            return payload
        }
        let ci = CIImage(cvPixelBuffer: pixelBuffer)
        if let c = detectWithCoreImage(ciImage: ci) {
            return c
        }
        if let enhanced = enhanceContrast(ciImage: ci),
           let v = detectWithVision(ciImage: enhanced) {
            return v
        }
        return nil
    }

    private static func firstQRPayload(from results: [VNObservation]?) -> String? {
        guard let barcodes = results as? [VNBarcodeObservation] else { return nil }
        for obs in barcodes where obs.symbology == .qr {
            if let payload = obs.payloadStringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
               !payload.isEmpty {
                return payload
            }
        }
        return nil
    }

    private static func detectWithVision(cgImage: CGImage) -> String? {
        let req = VNDetectBarcodesRequest()
        req.symbologies = [.qr]
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        guard (try? handler.perform([req])) != nil else { return nil }
        return firstQRPayload(from: req.results)
    }

    private static func detectWithVision(ciImage: CIImage) -> String? {
        let req = VNDetectBarcodesRequest()
        req.symbologies = [.qr]
        let handler = VNImageRequestHandler(ciImage: ciImage, options: [:])
        guard (try? handler.perform([req])) != nil else { return nil }
        return firstQRPayload(from: req.results)
    }

    private static func detectWithCoreImage(ciImage: CIImage) -> String? {
        guard let detector = qrDetector else { return nil }
        let features = detector.features(in: ciImage)
        for f in features {
            if let qr = f as? CIQRCodeFeature,
               let msg = qr.messageString?.trimmingCharacters(in: .whitespacesAndNewlines),
               !msg.isEmpty {
                return msg
            }
        }
        return nil
    }

    private static func enhanceContrast(ciImage: CIImage) -> CIImage? {
        guard let filter = CIFilter(name: "CIColorControls") else { return nil }
        filter.setValue(ciImage, forKey: kCIInputImageKey)
        filter.setValue(0.0, forKey: kCIInputSaturationKey)
        filter.setValue(1.85, forKey: kCIInputContrastKey)
        filter.setValue(0.0, forKey: kCIInputBrightnessKey)
        return filter.outputImage
    }

    private static func invert(ciImage: CIImage) -> CIImage? {
        guard let filter = CIFilter(name: "CIColorInvert") else { return nil }
        filter.setValue(ciImage, forKey: kCIInputImageKey)
        return filter.outputImage
    }

    /// Launches the native interactive macOS screenshot selector (`screencapture -i -x`).
    /// Completion fires on the main thread with `(qrPayload, cancelled, errorMessage)`.
    static func captureScreenRegion(completion: @escaping (String?, Bool, String?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let tmpURL = FileManager.default.temporaryDirectory
                .appendingPathComponent("totp-snip-\(UUID().uuidString).png")
            defer { try? FileManager.default.removeItem(at: tmpURL) }

            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
            proc.arguments = ["-i", "-x", "-t", "png", tmpURL.path]
            do {
                try proc.run()
                proc.waitUntilExit()
            } catch {
                DispatchQueue.main.async {
                    completion(nil, false, "Could not launch macOS screencapture.")
                }
                return
            }

            if !FileManager.default.fileExists(atPath: tmpURL.path) {
                DispatchQueue.main.async {
                    completion(nil, true, nil)
                }
                return
            }

            let decoded = decode(fileURL: tmpURL)
            DispatchQueue.main.async {
                if let payload = decoded {
                    completion(payload, false, nil)
                } else {
                    completion(nil, false, "No QR code found in the selected region.")
                }
            }
        }
    }
}

// MARK: - Live Webcam Capture (AVFoundation)

struct CameraDevice {
    let uniqueID: String
    let name: String
}

final class CameraCapture: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let queue = DispatchQueue(label: "com.gitmibrahim.totp-codes-tray.camera")
    private let videoOutput = AVCaptureVideoDataOutput()
    private(set) var previewLayer: AVCaptureVideoPreviewLayer?
    private var lastScanTime: TimeInterval = 0
    private var currentInput: AVCaptureDeviceInput?
    private var mirrorEnabled = true
    private var isStopped = false
    var onQRCode: ((String) -> Void)?
    var onError: ((String) -> Void)?

    static func listDevices() -> [CameraDevice] {
        let deviceTypes: [AVCaptureDevice.DeviceType]
        if #available(macOS 14.0, *) {
            deviceTypes = [.builtInWideAngleCamera, .external]
        } else {
            deviceTypes = [.builtInWideAngleCamera, .externalUnknown]
        }
        let discovery = AVCaptureDevice.DiscoverySession(
            deviceTypes: deviceTypes,
            mediaType: .video,
            position: .unspecified
        )
        return discovery.devices.map { CameraDevice(uniqueID: $0.uniqueID, name: $0.localizedName) }
    }

    static func ensurePermission(completion: @escaping (Bool) -> Void) {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            completion(true)
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { granted in
                DispatchQueue.main.async { completion(granted) }
            }
        default:
            completion(false)
        }
    }

    func makePreviewLayer() -> AVCaptureVideoPreviewLayer {
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        previewLayer = layer
        applyMirror()
        return layer
    }

    func setMirror(_ mirrored: Bool) {
        mirrorEnabled = mirrored
        applyMirror()
    }

    private func applyMirror() {
        guard let conn = previewLayer?.connection, conn.isVideoMirroringSupported else { return }
        conn.automaticallyAdjustsVideoMirroring = false
        conn.isVideoMirrored = mirrorEnabled
    }

    func start(deviceID: String) {
        isStopped = false
        queue.async { [weak self] in
            guard let self = self, !self.isStopped else { return }
            guard let device = AVCaptureDevice(uniqueID: deviceID) else {
                DispatchQueue.main.async {
                    self.onError?("Selected camera is unavailable.")
                }
                return
            }
            do {
                self.session.beginConfiguration()
                if self.session.canSetSessionPreset(.hd1280x720) {
                    self.session.sessionPreset = .hd1280x720
                } else {
                    self.session.sessionPreset = .high
                }
                if let old = self.currentInput {
                    self.session.removeInput(old)
                    self.currentInput = nil
                }
                let input = try AVCaptureDeviceInput(device: device)
                guard self.session.canAddInput(input) else {
                    self.session.commitConfiguration()
                    DispatchQueue.main.async {
                        self.onError?("Could not open camera input.")
                    }
                    return
                }
                self.session.addInput(input)
                self.currentInput = input

                if !self.session.outputs.contains(self.videoOutput) {
                    self.videoOutput.alwaysDiscardsLateVideoFrames = true
                    self.videoOutput.videoSettings = [
                        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
                    ]
                    self.videoOutput.setSampleBufferDelegate(self, queue: self.queue)
                    if self.session.canAddOutput(self.videoOutput) {
                        self.session.addOutput(self.videoOutput)
                    }
                }
                self.session.commitConfiguration()

                if !self.session.isRunning {
                    self.session.startRunning()
                }
                DispatchQueue.main.async {
                    self.applyMirror()
                }
            } catch {
                self.session.commitConfiguration()
                DispatchQueue.main.async {
                    self.onError?("Failed to start camera: \(error.localizedDescription)")
                }
            }
        }
    }

    func stop() {
        isStopped = true
        queue.async { [weak self] in
            guard let self = self else { return }
            self.videoOutput.setSampleBufferDelegate(nil, queue: nil)
            if self.session.isRunning {
                self.session.stopRunning()
            }
        }
    }

    func captureOutput(
        _ output: AVCaptureOutput,
        didOutput sampleBuffer: CMSampleBuffer,
        from connection: AVCaptureConnection
    ) {
        guard !isStopped else { return }
        let now = ProcessInfo.processInfo.systemUptime
        guard now - lastScanTime >= 0.16 else { return }
        lastScanTime = now

        guard let pb = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        if let payload = QrScanner.decode(pixelBuffer: pb) {
            let cb = onQRCode
            DispatchQueue.main.async {
                cb?(payload)
            }
        }
    }
}
