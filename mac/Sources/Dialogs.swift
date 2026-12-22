// Dialogs.swift - Light/dark palette & all native macOS dialogs matching Windows/Linux
//
// - Palette (exact light & dark colors matching TotpTray.cs / linux/totp_tray.py)
// - AntiGlareWindow (blackout backdrop across all monitors to kill phone reflections)
// - CameraQrWindow (16:9 live preview, camera picker, Mirror, Anti-glare, auto-detect)
// - ImportWindow (Scan screen, Open camera, Image file..., Paste image, URL textarea, preview)
// - ExportWindow (otpauth-migration:// vs otpauth://totp/..., Copy, Save file...)
// - ShortcutWindow (live key capture, Default, Disable, Save, Cancel)
// - UpdateWindow (release notes, download progress bar, Cancel, Download & Install)

import AppKit
import Carbon.HIToolbox
import Foundation
import UniformTypeIdentifiers

// MARK: - Palette

struct Palette {
    let border: NSColor
    let bg: NSColor
    let rowAlt: NSColor
    let inputBg: NSColor
    let name: NSColor
    let muted: NSColor
    let text: NSColor
    let blue: NSColor
    let red: NSColor
    let green: NSColor
    let sel: NSColor

    private static func rgb(_ r: Int, _ g: Int, _ b: Int) -> NSColor {
        NSColor(srgbRed: CGFloat(r) / 255.0, green: CGFloat(g) / 255.0, blue: CGFloat(b) / 255.0, alpha: 1.0)
    }

    static let light = Palette(
        border: rgb(190, 196, 208),
        bg: rgb(255, 255, 255),
        rowAlt: rgb(243, 246, 251),
        inputBg: rgb(255, 255, 255),
        name: rgb(45, 50, 66),
        muted: rgb(95, 102, 120),
        text: rgb(15, 20, 35),
        blue: rgb(30, 100, 220),
        red: rgb(210, 40, 40),
        green: rgb(15, 140, 65),
        sel: rgb(214, 228, 255)
    )

    static let dark = Palette(
        border: rgb(72, 75, 88),
        bg: rgb(30, 31, 38),
        rowAlt: rgb(38, 40, 49),
        inputBg: rgb(48, 50, 60),
        name: rgb(232, 234, 242),
        muted: rgb(150, 157, 175),
        text: rgb(255, 255, 255),
        blue: rgb(90, 150, 255),
        red: rgb(255, 105, 105),
        green: rgb(90, 205, 130),
        sel: rgb(55, 70, 105)
    )

    static var current: Palette {
        Settings.dark ? .dark : .light
    }
}

// MARK: - Small UI Helpers

final class SolidButton: NSButton {
    var fillColor: NSColor = Palette.light.blue { didSet { needsDisplay = true } }
    var hoverFillColor: NSColor?
    var labelColor: NSColor = .white { didSet { needsDisplay = true } }
    var cornerRadius: CGFloat = 4
    var buttonFont: NSFont = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
    private var hovering = false
    private var tracking: NSTrackingArea?

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { isEnabled && !isHidden }

    convenience init(title: String, target: AnyObject?, action: Selector?) {
        self.init(frame: .zero)
        self.title = title
        self.target = target
        self.action = action
        self.isBordered = false
        self.setButtonType(.momentaryChange)
        self.wantsLayer = true
    }

    override func becomeFirstResponder() -> Bool { needsDisplay = true; return super.becomeFirstResponder() }
    override func resignFirstResponder() -> Bool { needsDisplay = true; return super.resignFirstResponder() }

    override func keyDown(with event: NSEvent) {
        if isEnabled && (event.keyCode == 36 || event.keyCode == 76 || event.keyCode == 49) {
            sendAction(action, to: target)
            return
        }
        super.keyDown(with: event)
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let t = tracking { removeTrackingArea(t) }
        let t = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways], owner: self, userInfo: nil)
        addTrackingArea(t)
        tracking = t
    }

    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds, xRadius: cornerRadius, yRadius: cornerRadius)
        let base = (hovering ? (hoverFillColor ?? fillColor.blended(withFraction: 0.12, of: .white) ?? fillColor) : fillColor)
        let fill = isEnabled ? base : base.withAlphaComponent(0.45)
        fill.setFill()
        path.fill()

        let attrs: [NSAttributedString.Key: Any] = [
            .font: buttonFont,
            .foregroundColor: isEnabled ? labelColor : labelColor.withAlphaComponent(0.7),
        ]
        let s = title as NSString
        let sz = s.size(withAttributes: attrs)
        let pt = NSPoint(x: (bounds.width - sz.width) / 2.0, y: (bounds.height - sz.height) / 2.0)
        s.draw(at: pt, withAttributes: attrs)

        if window?.firstResponder === self && isEnabled {
            let ring = NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: max(1, cornerRadius - 1), yRadius: max(1, cornerRadius - 1))
            ring.lineWidth = 1.5
            let pattern: [CGFloat] = [2, 2]
            ring.setLineDash(pattern, count: 2, phase: 0)
            labelColor.setStroke()
            ring.stroke()
        }
    }
}

final class OutlineButton: NSButton {
    var bgColor: NSColor = Palette.light.rowAlt { didSet { needsDisplay = true } }
    var borderColor: NSColor = Palette.light.border { didSet { needsDisplay = true } }
    var labelColor: NSColor = Palette.light.name { didSet { needsDisplay = true } }
    var hoverBgColor: NSColor = Palette.light.sel { didSet { needsDisplay = true } }
    var cornerRadius: CGFloat = 4
    var buttonFont: NSFont = NSFont.systemFont(ofSize: 12, weight: .medium)
    private var hovering = false
    private var tracking: NSTrackingArea?

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { isEnabled && !isHidden }

    convenience init(title: String, target: AnyObject?, action: Selector?) {
        self.init(frame: .zero)
        self.title = title
        self.target = target
        self.action = action
        self.isBordered = false
        self.setButtonType(.momentaryChange)
    }

    override func becomeFirstResponder() -> Bool { needsDisplay = true; return super.becomeFirstResponder() }
    override func resignFirstResponder() -> Bool { needsDisplay = true; return super.resignFirstResponder() }

    override func keyDown(with event: NSEvent) {
        if isEnabled && (event.keyCode == 36 || event.keyCode == 76 || event.keyCode == 49) {
            sendAction(action, to: target)
            return
        }
        super.keyDown(with: event)
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let t = tracking { removeTrackingArea(t) }
        let t = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways], owner: self, userInfo: nil)
        addTrackingArea(t)
        tracking = t
    }

    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }

    override func draw(_ dirtyRect: NSRect) {
        let r = bounds.insetBy(dx: 0.5, dy: 0.5)
        let path = NSBezierPath(roundedRect: r, xRadius: cornerRadius, yRadius: cornerRadius)
        (hovering && isEnabled ? hoverBgColor : bgColor).setFill()
        path.fill()
        borderColor.setStroke()
        path.lineWidth = 1
        path.stroke()

        let attrs: [NSAttributedString.Key: Any] = [
            .font: buttonFont,
            .foregroundColor: isEnabled ? labelColor : labelColor.withAlphaComponent(0.5),
        ]
        let s = title as NSString
        let sz = s.size(withAttributes: attrs)
        s.draw(at: NSPoint(x: (bounds.width - sz.width) / 2.0, y: (bounds.height - sz.height) / 2.0), withAttributes: attrs)

        if window?.firstResponder === self && isEnabled {
            let ring = NSBezierPath(roundedRect: bounds.insetBy(dx: 2, dy: 2), xRadius: max(1, cornerRadius - 1), yRadius: max(1, cornerRadius - 1))
            ring.lineWidth = 1.5
            let pattern: [CGFloat] = [2, 2]
            ring.setLineDash(pattern, count: 2, phase: 0)
            Palette.current.blue.setStroke()
            ring.stroke()
        }
    }
}

final class FlippedView: NSView {
    var bgColor: NSColor? { didSet { needsDisplay = true } }
    override var isFlipped: Bool { true }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        if #available(macOS 14.0, *) { clipsToBounds = true }
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        if #available(macOS 14.0, *) { clipsToBounds = true }
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let c = bgColor else { return }
        let r = dirtyRect.intersection(bounds)
        guard !r.isNull && !r.isEmpty else { return }
        c.setFill()
        r.fill()
    }
}

func makeLabel(_ text: String, font: NSFont = .systemFont(ofSize: 12.5), color: NSColor, wrapping: Bool = false) -> NSTextField {
    let lbl = wrapping ? NSTextField(wrappingLabelWithString: text) : NSTextField(labelWithString: text)
    lbl.font = font
    lbl.textColor = color
    lbl.backgroundColor = .clear
    lbl.isBordered = false
    lbl.isEditable = false
    lbl.isSelectable = false
    if !wrapping {
        lbl.lineBreakMode = .byTruncatingTail
    }
    return lbl
}

func applyDialogAppearance(_ window: NSWindow) {
    window.appearance = NSAppearance(named: Settings.dark ? .darkAqua : .aqua)
    window.backgroundColor = Palette.current.bg
}

func activateApp() {
    if #available(macOS 14.0, *) {
        NSApp.activate()
    } else {
        NSApp.activate(ignoringOtherApps: true)
    }
}

// MARK: - Anti-Glare Blackout Backdrop

final class AntiGlareController {
    private var windows: [NSWindow] = []

    func show() {
        hide()
        for screen in NSScreen.screens {
            let win = NSWindow(
                contentRect: screen.frame,
                styleMask: [.borderless],
                backing: .buffered,
                defer: false,
                screen: screen
            )
            win.backgroundColor = .black
            win.level = NSWindow.Level(rawValue: NSWindow.Level.floating.rawValue - 1)
            win.ignoresMouseEvents = true
            win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            win.isReleasedWhenClosed = false
            win.orderFrontRegardless()
            windows.append(win)
        }
    }

    func hide() {
        for win in windows {
            win.orderOut(nil)
            win.close()
        }
        windows.removeAll()
    }
}

// MARK: - Camera QR Scanner Window

final class CameraQrWindowController: NSObject, NSWindowDelegate {
    let window: NSWindow
    private let onResult: (String?) -> Void
    private let capture = CameraCapture()
    private let antiGlare = AntiGlareController()
    private var devices: [CameraDevice] = []
    private let devicePopup = NSPopUpButton()
    private let mirrorCheck = NSButton(checkboxWithTitle: "Mirror", target: nil, action: nil)
    private let glareCheck = NSButton(checkboxWithTitle: "Anti-glare", target: nil, action: nil)
    private let previewContainer = NSView()
    private var previewLayer: CALayer?
    private let statusLabel: NSTextField
    private var completed = false

    init(onResult: @escaping (String?) -> Void) {
        self.onResult = onResult
        let pal = Palette.current
        self.statusLabel = makeLabel("Starting camera...", font: .systemFont(ofSize: 12), color: pal.muted)

        let w: CGFloat = 660
        let h: CGFloat = 468
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "Scan QR Code with Camera"
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.delegate = self
        applyDialogAppearance(window)

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: w, height: h))
        root.bgColor = pal.bg
        window.contentView = root

        let help = makeLabel(
            "Hold your phone's QR code steady in front of the camera. Scanning happens automatically.",
            font: .systemFont(ofSize: 12.5),
            color: pal.name
        )
        help.frame = NSRect(x: 16, y: 12, width: w - 32, height: 18)
        root.addSubview(help)

        // Controls row
        devicePopup.frame = NSRect(x: 16, y: 36, width: 320, height: 26)
        devicePopup.target = self
        devicePopup.action = #selector(deviceChanged)
        root.addSubview(devicePopup)

        mirrorCheck.frame = NSRect(x: 348, y: 39, width: 80, height: 20)
        mirrorCheck.state = .on
        mirrorCheck.target = self
        mirrorCheck.action = #selector(mirrorToggled)
        root.addSubview(mirrorCheck)

        glareCheck.frame = NSRect(x: 432, y: 39, width: 96, height: 20)
        glareCheck.state = .off
        glareCheck.target = self
        glareCheck.action = #selector(glareToggled)
        root.addSubview(glareCheck)

        // 16:9 preview box
        let pw = w - 32
        let ph = floor(pw * 9.0 / 16.0)
        previewContainer.frame = NSRect(x: 16, y: 70, width: pw, height: ph)
        previewContainer.wantsLayer = true
        previewContainer.layer?.backgroundColor = NSColor.black.cgColor
        previewContainer.layer?.cornerRadius = 4
        previewContainer.layer?.masksToBounds = true
        root.addSubview(previewContainer)

        let bottomY = 70 + ph + 10
        statusLabel.frame = NSRect(x: 16, y: bottomY + 5, width: w - 120, height: 18)
        root.addSubview(statusLabel)

        let cancelBtn = OutlineButton(title: "Cancel", target: self, action: #selector(cancelClicked))
        cancelBtn.bgColor = pal.rowAlt
        cancelBtn.borderColor = pal.border
        cancelBtn.labelColor = pal.name
        cancelBtn.hoverBgColor = pal.sel
        cancelBtn.frame = NSRect(x: w - 96, y: bottomY, width: 80, height: 28)
        root.addSubview(cancelBtn)

        let totalH = bottomY + 42
        window.setContentSize(NSSize(width: w, height: totalH))
        root.frame = NSRect(x: 0, y: 0, width: w, height: totalH)

        capture.onQRCode = { [weak self] payload in
            self?.handleDecoded(payload)
        }
        capture.onError = { [weak self] msg in
            guard let self = self else { return }
            self.statusLabel.textColor = Palette.current.red
            self.statusLabel.stringValue = msg
        }

        window.center()
    }

    func show() {
        activateApp()
        window.makeKeyAndOrderFront(nil)
        CameraCapture.ensurePermission { [weak self] granted in
            guard let self = self else { return }
            guard granted else {
                self.statusLabel.textColor = Palette.current.red
                self.statusLabel.stringValue = "Camera permission denied. Enable in System Settings → Privacy & Security → Camera."
                return
            }
            self.setupDevicesAndStart()
        }
    }

    private func setupDevicesAndStart() {
        devices = CameraCapture.listDevices()
        devicePopup.removeAllItems()
        guard !devices.isEmpty else {
            statusLabel.textColor = Palette.current.red
            statusLabel.stringValue = "No camera found."
            return
        }
        for d in devices {
            devicePopup.addItem(withTitle: d.name)
        }
        let layer = capture.makePreviewLayer()
        layer.frame = previewContainer.bounds
        layer.autoresizingMask = [.layerWidthSizable, .layerHeightSizable]
        previewContainer.layer?.addSublayer(layer)
        previewLayer = layer
        capture.setMirror(mirrorCheck.state == .on)

        statusLabel.textColor = Palette.current.muted
        statusLabel.stringValue = "Scanning for QR code..."
        capture.start(deviceID: devices[0].uniqueID)
    }

    @objc private func deviceChanged() {
        let idx = devicePopup.indexOfSelectedItem
        guard idx >= 0, idx < devices.count else { return }
        capture.start(deviceID: devices[idx].uniqueID)
    }

    @objc private func mirrorToggled() {
        capture.setMirror(mirrorCheck.state == .on)
    }

    @objc private func glareToggled() {
        if glareCheck.state == .on {
            antiGlare.show()
            window.orderFrontRegardless()
        } else {
            antiGlare.hide()
        }
    }

    private func handleDecoded(_ payload: String) {
        guard !completed else { return }
        completed = true
        statusLabel.textColor = Palette.current.green
        statusLabel.stringValue = "QR code detected!"
        cleanup()
        window.close()
        onResult(payload)
    }

    @objc private func cancelClicked() {
        guard !completed else { return }
        completed = true
        cleanup()
        window.close()
        onResult(nil)
    }

    func windowWillClose(_ notification: Notification) {
        if !completed {
            completed = true
            cleanup()
            onResult(nil)
        }
    }

    private func cleanup() {
        capture.stop()
        antiGlare.hide()
    }
}

// MARK: - Bulk Import Window

final class PasteImageTextView: NSTextView {
    var onPasteImage: (() -> Void)?

    override func paste(_ sender: Any?) {
        let hasText = (Clipboard.readText()?.isEmpty == false)
        if !hasText && Clipboard.readImage() != nil {
            onPasteImage?()
            return
        }
        super.paste(sender)
    }
}

final class ImportWindowController: NSObject, NSWindowDelegate, NSTextViewDelegate {
    let window: NSWindow
    private let existingAccounts: [Account]
    private let onImported: (Int) -> Void
    private let textView = PasteImageTextView()
    private let previewLabel: NSTextField
    private let importButton: SolidButton
    private var batch = ImportBatch()
    private var activeCamera: CameraQrWindowController?

    init(accounts: [Account], onImported: @escaping (Int) -> Void) {
        self.existingAccounts = accounts
        self.onImported = onImported
        let pal = Palette.current
        self.previewLabel = makeLabel("", font: .systemFont(ofSize: 12), color: pal.muted)
        self.importButton = SolidButton(title: "Import", target: nil, action: nil)

        let w: CGFloat = 468
        let h: CGFloat = 304
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "Import from Google Authenticator"
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.delegate = self
        applyDialogAppearance(window)

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: w, height: h))
        root.bgColor = pal.bg
        window.contentView = root

        let help = makeLabel(
            "Scan a QR code to extract its link, or paste otpauth-migration:// / otpauth:// URL(s) below:",
            font: .systemFont(ofSize: 12.5),
            color: pal.name,
            wrapping: true
        )
        help.frame = NSRect(x: 16, y: 12, width: w - 32, height: 34)
        root.addSubview(help)

        // 4 action buttons
        let actions: [(String, Selector)] = [
            ("Scan screen", #selector(scanScreen)),
            ("Open camera", #selector(scanCamera)),
            ("Image file...", #selector(scanFile)),
            ("Paste image", #selector(scanClipboard)),
        ]
        let gap: CGFloat = 8
        let bw = (w - 32 - gap * 3) / 4.0
        for (i, (label, sel)) in actions.enumerated() {
            let b = OutlineButton(title: label, target: self, action: sel)
            b.bgColor = pal.rowAlt
            b.borderColor = pal.border
            b.labelColor = pal.name
            b.hoverBgColor = pal.sel
            b.frame = NSRect(x: 16 + CGFloat(i) * (bw + gap), y: 52, width: bw, height: 28)
            root.addSubview(b)
        }

        // Scrollable text view
        let scroll = NSScrollView(frame: NSRect(x: 16, y: 90, width: w - 32, height: 138))
        scroll.hasVerticalScroller = true
        scroll.borderType = .lineBorder
        scroll.wantsLayer = true
        scroll.layer?.borderColor = pal.border.cgColor
        scroll.layer?.borderWidth = 1

        textView.frame = NSRect(x: 0, y: 0, width: w - 32, height: 138)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.textContainer?.widthTracksTextView = true
        textView.font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .regular)
        textView.textColor = pal.text
        textView.backgroundColor = pal.inputBg
        textView.isRichText = false
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.delegate = self
        textView.onPasteImage = { [weak self] in
            self?.scanClipboard()
        }
        scroll.documentView = textView
        root.addSubview(scroll)

        previewLabel.frame = NSRect(x: 16, y: 236, width: w - 32, height: 18)
        root.addSubview(previewLabel)

        importButton.target = self
        importButton.action = #selector(doImport)
        importButton.fillColor = pal.blue
        importButton.frame = NSRect(x: w - 186, y: 262, width: 82, height: 30)
        root.addSubview(importButton)

        let cancelBtn = OutlineButton(title: "Cancel", target: self, action: #selector(cancelClicked))
        cancelBtn.bgColor = pal.rowAlt
        cancelBtn.borderColor = pal.border
        cancelBtn.labelColor = pal.name
        cancelBtn.hoverBgColor = pal.sel
        cancelBtn.frame = NSRect(x: w - 96, y: 262, width: 80, height: 30)
        root.addSubview(cancelBtn)

        updatePreview()
        window.center()
    }

    func show() {
        activateApp()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(textView)
    }

    func textDidChange(_ notification: Notification) {
        updatePreview()
    }

    private func setStatus(_ text: String, color: NSColor) {
        previewLabel.stringValue = text
        previewLabel.textColor = color
    }

    private func updatePreview() {
        let txt = textView.string
        batch = OtpImport.parseText(txt, existing: existingAccounts)
        let pal = Palette.current
        if txt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            importButton.isEnabled = false
            setStatus("Scan a QR code or paste one or more URLs above.", color: pal.muted)
            return
        }
        if !batch.ready.isEmpty {
            importButton.isEnabled = true
            var parts = ["Ready to import \(batch.ready.count) account(s)"]
            if batch.duplicates > 0 { parts.append("\(batch.duplicates) duplicate") }
            if batch.unsupported > 0 { parts.append("\(batch.unsupported) unsupported") }
            if batch.invalidUrls > 0 { parts.append("\(batch.invalidUrls) invalid") }
            setStatus(parts.joined(separator: " • "), color: pal.green)
        } else if batch.duplicates > 0 {
            importButton.isEnabled = false
            setStatus("All \(batch.duplicates) account(s) already exist.", color: pal.muted)
        } else if batch.unsupported > 0 {
            importButton.isEnabled = false
            setStatus("\(batch.unsupported) unsupported entry (only SHA1 / 6-digit / 30s TOTP supported).", color: pal.red)
        } else {
            importButton.isEnabled = false
            setStatus("No valid otpauth:// or otpauth-migration:// URL found.", color: pal.red)
        }
    }

    private func appendScanned(_ payload: String) {
        let trimmed = payload.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let existing = Set(textView.string.components(separatedBy: .newlines).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty })
        if textView.string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            textView.string = trimmed
        } else if !existing.contains(trimmed) {
            textView.string += "\n" + trimmed
        }
        updatePreview()
    }

    @objc private func scanScreen() {
        window.orderOut(nil)
        QrScanner.captureScreenRegion { [weak self] payload, cancelled, errMsg in
            guard let self = self else { return }
            self.window.makeKeyAndOrderFront(nil)
            if cancelled { return }
            if let payload = payload {
                self.appendScanned(payload)
            } else {
                self.setStatus(errMsg ?? "No QR code found.", color: Palette.current.red)
            }
        }
    }

    @objc private func scanCamera() {
        let cam = CameraQrWindowController { [weak self] payload in
            guard let self = self else { return }
            self.activeCamera = nil
            self.window.makeKeyAndOrderFront(nil)
            if let payload = payload {
                self.appendScanned(payload)
            }
        }
        activeCamera = cam
        cam.show()
    }

    @objc private func scanFile() {
        let panel = NSOpenPanel()
        panel.title = "Select QR Code Image"
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.png, .jpeg, .bmp, .gif, .tiff, .heic]
        panel.level = .floating
        if panel.runModal() == .OK, let url = panel.url {
            if let payload = QrScanner.decode(fileURL: url) {
                appendScanned(payload)
            } else {
                setStatus("No QR code found in selected image.", color: Palette.current.red)
            }
        }
    }

    @objc private func scanClipboard() {
        if let img = Clipboard.readImage() {
            if let payload = QrScanner.decode(image: img) {
                appendScanned(payload)
            } else {
                setStatus("No QR code found in clipboard image.", color: Palette.current.red)
            }
        } else if let txt = Clipboard.readText(), !txt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            appendScanned(txt)
        } else {
            setStatus("Clipboard does not contain an image or URL.", color: Palette.current.red)
        }
    }

    @objc private func doImport() {
        guard !batch.ready.isEmpty else { return }
        let added = batch.ready.count
        var combined = existingAccounts
        combined.append(contentsOf: batch.ready)
        do {
            try Store.save(combined)
        } catch {
            setStatus("Could not save accounts.", color: Palette.current.red)
            return
        }
        window.close()
        onImported(added)
    }

    @objc private func cancelClicked() {
        window.close()
    }
}

// MARK: - Export Window

final class ExportWindowController: NSObject, NSWindowDelegate {
    let window: NSWindow
    private let accounts: [Account]
    private let rbMigration = NSButton(radioButtonWithTitle: "Google Authenticator link (otpauth-migration://)", target: nil, action: nil)
    private let rbOtpauth = NSButton(radioButtonWithTitle: "Standard links (otpauth://totp/..., one per line)", target: nil, action: nil)
    private let textView = NSTextView()
    private let statusLabel: NSTextField
    private let copyBtn: SolidButton
    private let saveBtn: OutlineButton

    init(accounts: [Account]) {
        self.accounts = accounts
        let pal = Palette.current
        self.statusLabel = makeLabel("", font: .systemFont(ofSize: 12), color: pal.muted)
        self.copyBtn = SolidButton(title: "Copy", target: nil, action: nil)
        self.saveBtn = OutlineButton(title: "Save file...", target: nil, action: nil)

        let w: CGFloat = 468
        let h: CGFloat = 312
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "Export Accounts"
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.delegate = self
        applyDialogAppearance(window)

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: w, height: h))
        root.bgColor = pal.bg
        window.contentView = root

        rbMigration.frame = NSRect(x: 16, y: 12, width: w - 32, height: 20)
        rbMigration.state = .on
        rbMigration.target = self
        rbMigration.action = #selector(formatChanged)
        root.addSubview(rbMigration)

        rbOtpauth.frame = NSRect(x: 16, y: 36, width: w - 32, height: 20)
        rbOtpauth.state = .off
        rbOtpauth.target = self
        rbOtpauth.action = #selector(formatChanged)
        root.addSubview(rbOtpauth)

        let scroll = NSScrollView(frame: NSRect(x: 16, y: 64, width: w - 32, height: 170))
        scroll.hasVerticalScroller = true
        scroll.borderType = .lineBorder
        scroll.wantsLayer = true
        scroll.layer?.borderColor = pal.border.cgColor
        scroll.layer?.borderWidth = 1

        textView.frame = NSRect(x: 0, y: 0, width: w - 32, height: 170)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.textContainer?.widthTracksTextView = true
        textView.font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .regular)
        textView.textColor = pal.text
        textView.backgroundColor = pal.inputBg
        textView.isEditable = false
        textView.isSelectable = true
        scroll.documentView = textView
        root.addSubview(scroll)

        statusLabel.frame = NSRect(x: 16, y: 242, width: w - 32, height: 18)
        root.addSubview(statusLabel)

        copyBtn.target = self
        copyBtn.action = #selector(copyClicked)
        copyBtn.fillColor = pal.blue
        copyBtn.frame = NSRect(x: w - 294, y: 270, width: 82, height: 30)
        root.addSubview(copyBtn)

        saveBtn.target = self
        saveBtn.action = #selector(saveClicked)
        saveBtn.bgColor = pal.rowAlt
        saveBtn.borderColor = pal.border
        saveBtn.labelColor = pal.name
        saveBtn.hoverBgColor = pal.sel
        saveBtn.frame = NSRect(x: w - 204, y: 270, width: 100, height: 30)
        root.addSubview(saveBtn)

        let closeBtn = OutlineButton(title: "Close", target: self, action: #selector(closeClicked))
        closeBtn.bgColor = pal.rowAlt
        closeBtn.borderColor = pal.border
        closeBtn.labelColor = pal.name
        closeBtn.hoverBgColor = pal.sel
        closeBtn.frame = NSRect(x: w - 96, y: 270, width: 80, height: 30)
        root.addSubview(closeBtn)

        refresh()
        window.center()
    }

    func show() {
        activateApp()
        window.makeKeyAndOrderFront(nil)
    }

    @objc private func formatChanged() {
        refresh()
    }

    private func refresh() {
        let count = OtpExport.countExportable(accounts)
        let pal = Palette.current
        guard count > 0 else {
            textView.string = ""
            copyBtn.isEnabled = false
            saveBtn.isEnabled = false
            statusLabel.textColor = pal.muted
            statusLabel.stringValue = "No exportable accounts."
            return
        }
        let output = rbMigration.state == .on
            ? OtpExport.toMigrationUrl(accounts)
            : OtpExport.toOtpauthUrls(accounts)
        textView.string = output
        copyBtn.isEnabled = !output.isEmpty
        saveBtn.isEnabled = !output.isEmpty
        statusLabel.textColor = pal.muted
        statusLabel.stringValue = "Exporting \(count) account(s). Contains unencrypted secrets — keep safe."
    }

    @objc private func copyClicked() {
        let txt = textView.string
        guard !txt.isEmpty else { return }
        Clipboard.copyText(txt, clearAfterSeconds: 60)
        statusLabel.textColor = Palette.current.green
        statusLabel.stringValue = "Copied to clipboard (auto-clears in 60s)."
    }

    @objc private func saveClicked() {
        let txt = textView.string
        guard !txt.isEmpty else { return }
        let panel = NSSavePanel()
        panel.title = "Save Exported Accounts"
        panel.nameFieldStringValue = rbMigration.state == .on ? "totp-migration.txt" : "totp-accounts.txt"
        panel.allowedContentTypes = [.plainText]
        panel.level = .floating
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try AppPaths.writePrivateFile(Data(txt.utf8), to: url)
                statusLabel.textColor = Palette.current.green
                statusLabel.stringValue = "Saved to \(url.lastPathComponent)."
            } catch {
                statusLabel.textColor = Palette.current.red
                statusLabel.stringValue = "Could not save file."
            }
        }
    }

    @objc private func closeClicked() {
        window.close()
    }
}

// MARK: - Shortcut Recorder Window

final class ShortcutCaptureView: NSView {
    var displayText: String = "" { didSet { needsDisplay = true } }
    var onCaptured: ((ShortcutSpec) -> Void)?
    override var acceptsFirstResponder: Bool { true }
    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        let pal = Palette.current
        let r = bounds.insetBy(dx: 0.5, dy: 0.5)
        let path = NSBezierPath(roundedRect: r, xRadius: 4, yRadius: 4)
        pal.inputBg.setFill()
        path.fill()
        (window?.firstResponder === self ? pal.blue : pal.border).setStroke()
        path.lineWidth = window?.firstResponder === self ? 1.5 : 1.0
        path.stroke()

        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 15, weight: .semibold),
            .foregroundColor: pal.text,
        ]
        let s = displayText as NSString
        let sz = s.size(withAttributes: attrs)
        s.draw(at: NSPoint(x: (bounds.width - sz.width) / 2.0, y: (bounds.height - sz.height) / 2.0), withAttributes: attrs)
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        needsDisplay = true
    }

    override func keyDown(with event: NSEvent) {
        let flags = event.modifierFlags.intersection([.control, .option, .shift, .command])
        if event.keyCode == UInt16(kVK_Escape) && flags.isEmpty {
            window?.close()
            return
        }
        guard let keyName = MacKeyCodes.keyName(for: event.keyCode) else { return }
        let spec = ShortcutSpec(
            ctrl: flags.contains(.control),
            alt: flags.contains(.option),
            shift: flags.contains(.shift),
            cmd: flags.contains(.command),
            key: keyName
        )
        if spec.isValid {
            onCaptured?(spec)
        }
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if window?.firstResponder === self {
            keyDown(with: event)
            return true
        }
        return super.performKeyEquivalent(with: event)
    }
}

final class ShortcutWindowController: NSObject, NSWindowDelegate {
    let window: NSWindow
    private var pendingSpec: ShortcutSpec
    private let onSave: (ShortcutSpec) -> Void
    private let onCloseCallback: () -> Void
    private let captureBox = ShortcutCaptureView()
    private let statusLabel: NSTextField

    init(current: ShortcutSpec, onSave: @escaping (ShortcutSpec) -> Void, onClose: @escaping () -> Void) {
        self.pendingSpec = current
        self.onSave = onSave
        self.onCloseCallback = onClose
        let pal = Palette.current
        self.statusLabel = makeLabel("Listening... press a new combination.", font: .systemFont(ofSize: 12), color: pal.blue)

        let w: CGFloat = 392
        let h: CGFloat = 178
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "Open Shortcut"
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.delegate = self
        applyDialogAppearance(window)

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: w, height: h))
        root.bgColor = pal.bg
        window.contentView = root

        let help = makeLabel(
            "Click the box and press your shortcut (e.g. ⌃⌘T, ⌥⇧T, F9):",
            font: .systemFont(ofSize: 12.5),
            color: pal.name
        )
        help.frame = NSRect(x: 16, y: 14, width: w - 32, height: 18)
        root.addSubview(help)

        captureBox.frame = NSRect(x: 16, y: 42, width: w - 32, height: 42)
        captureBox.displayText = pendingSpec.display()
        captureBox.onCaptured = { [weak self] spec in
            guard let self = self else { return }
            self.pendingSpec = spec
            self.captureBox.displayText = spec.display()
            self.statusLabel.textColor = Palette.current.green
            self.statusLabel.stringValue = "Captured \(spec.display()). Click Save to apply."
        }
        root.addSubview(captureBox)

        statusLabel.frame = NSRect(x: 16, y: 94, width: w - 32, height: 18)
        root.addSubview(statusLabel)

        let defBtn = OutlineButton(title: "Default", target: self, action: #selector(defaultClicked))
        defBtn.bgColor = pal.rowAlt; defBtn.borderColor = pal.border; defBtn.labelColor = pal.name; defBtn.hoverBgColor = pal.sel
        defBtn.frame = NSRect(x: 16, y: 128, width: 76, height: 30)
        root.addSubview(defBtn)

        let disBtn = OutlineButton(title: "Disable", target: self, action: #selector(disableClicked))
        disBtn.bgColor = pal.rowAlt; disBtn.borderColor = pal.border; disBtn.labelColor = pal.name; disBtn.hoverBgColor = pal.sel
        disBtn.frame = NSRect(x: 100, y: 128, width: 76, height: 30)
        root.addSubview(disBtn)

        let saveBtn = SolidButton(title: "Save", target: self, action: #selector(saveClicked))
        saveBtn.fillColor = pal.blue
        saveBtn.frame = NSRect(x: w - 178, y: 128, width: 76, height: 30)
        root.addSubview(saveBtn)

        let cancelBtn = OutlineButton(title: "Cancel", target: self, action: #selector(cancelClicked))
        cancelBtn.bgColor = pal.rowAlt; cancelBtn.borderColor = pal.border; cancelBtn.labelColor = pal.name; cancelBtn.hoverBgColor = pal.sel
        cancelBtn.frame = NSRect(x: w - 94, y: 128, width: 78, height: 30)
        root.addSubview(cancelBtn)

        window.center()
    }

    func show() {
        activateApp()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(captureBox)
    }

    @objc private func defaultClicked() {
        pendingSpec = ShortcutSpec.parse(AppConfig.defaultShortcut)
        captureBox.displayText = pendingSpec.display()
        statusLabel.textColor = Palette.current.blue
        statusLabel.stringValue = "Reset to default (\(pendingSpec.display()))."
    }

    @objc private func disableClicked() {
        pendingSpec = ShortcutSpec()
        captureBox.displayText = "(disabled)"
        statusLabel.textColor = Palette.current.muted
        statusLabel.stringValue = "Shortcut will be disabled."
    }

    @objc private func saveClicked() {
        onSave(pendingSpec)
        window.close()
    }

    @objc private func cancelClicked() {
        window.close()
    }

    func windowWillClose(_ notification: Notification) {
        onCloseCallback()
    }
}

// MARK: - Update Dialog

final class UpdateWindowController: NSObject, NSWindowDelegate {
    let window: NSWindow
    private let info: UpdateInfo
    private let progressBar = NSProgressIndicator()
    private let statusLabel: NSTextField
    private let installBtn: SolidButton
    private let laterBtn: OutlineButton
    private var downloading = false
    private var cancelled = false

    init(info: UpdateInfo) {
        self.info = info
        let pal = Palette.current
        self.statusLabel = makeLabel("Click Download & Install to upgrade and restart automatically.", font: .systemFont(ofSize: 12), color: pal.muted)
        self.installBtn = SolidButton(title: "Download & Install", target: nil, action: nil)
        self.laterBtn = OutlineButton(title: "Later", target: nil, action: nil)

        let w: CGFloat = 468
        let h: CGFloat = 290
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: w, height: h),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "Update Available"
        window.isReleasedWhenClosed = false
        window.level = .floating
        window.delegate = self
        applyDialogAppearance(window)

        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: w, height: h))
        root.bgColor = pal.bg
        window.contentView = root

        let cur = Updater.formatVersion(Updater.currentVersion())
        let rem = Updater.formatVersion(info.remoteVersion)
        let title = makeLabel("A new version is available: \(cur) → \(rem)", font: .systemFont(ofSize: 14, weight: .semibold), color: pal.text)
        title.frame = NSRect(x: 16, y: 14, width: w - 32, height: 22)
        root.addSubview(title)

        var metaParts = ["Source: \(info.sourceLabel)", info.fileName]
        let sz = Updater.formatSize(info.sizeBytes)
        if !sz.isEmpty { metaParts.append(sz) }
        let meta = makeLabel(metaParts.joined(separator: " • "), font: .systemFont(ofSize: 11.5), color: pal.muted)
        meta.frame = NSRect(x: 16, y: 38, width: w - 32, height: 16)
        root.addSubview(meta)

        let scroll = NSScrollView(frame: NSRect(x: 16, y: 62, width: w - 32, height: 136))
        scroll.hasVerticalScroller = true
        scroll.borderType = .lineBorder
        scroll.wantsLayer = true
        scroll.layer?.borderColor = pal.border.cgColor
        scroll.layer?.borderWidth = 1

        let notesView = NSTextView(frame: NSRect(x: 0, y: 0, width: w - 32, height: 136))
        notesView.isVerticallyResizable = true
        notesView.isHorizontallyResizable = false
        notesView.autoresizingMask = [.width]
        notesView.textContainer?.widthTracksTextView = true
        notesView.isEditable = false
        notesView.isSelectable = true
        notesView.font = NSFont.systemFont(ofSize: 12)
        notesView.textColor = pal.name
        notesView.backgroundColor = pal.inputBg
        notesView.string = info.releaseNotes.isEmpty ? "No release notes provided." : info.releaseNotes
        scroll.documentView = notesView
        root.addSubview(scroll)

        progressBar.frame = NSRect(x: 16, y: 206, width: w - 32, height: 12)
        progressBar.isIndeterminate = false
        progressBar.minValue = 0
        progressBar.maxValue = 100
        progressBar.doubleValue = 0
        progressBar.isHidden = true
        root.addSubview(progressBar)

        statusLabel.frame = NSRect(x: 16, y: 222, width: w - 32, height: 18)
        root.addSubview(statusLabel)

        installBtn.target = self
        installBtn.action = #selector(startDownload)
        installBtn.fillColor = pal.blue
        installBtn.frame = NSRect(x: w - 252, y: 248, width: 148, height: 30)
        root.addSubview(installBtn)

        laterBtn.target = self
        laterBtn.action = #selector(laterClicked)
        laterBtn.bgColor = pal.rowAlt
        laterBtn.borderColor = pal.border
        laterBtn.labelColor = pal.name
        laterBtn.hoverBgColor = pal.sel
        laterBtn.frame = NSRect(x: w - 96, y: 248, width: 80, height: 30)
        root.addSubview(laterBtn)

        window.center()
    }

    func show() {
        activateApp()
        window.makeKeyAndOrderFront(nil)
    }

    @objc private func startDownload() {
        guard !downloading else { return }
        downloading = true
        cancelled = false
        installBtn.isEnabled = false
        laterBtn.title = "Cancel"
        progressBar.isHidden = false
        progressBar.doubleValue = 0
        statusLabel.textColor = Palette.current.blue
        statusLabel.stringValue = "Downloading \(info.fileName)..."

        let dlDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("totp-dl-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(
            at: dlDir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        let dest = dlDir.appendingPathComponent(info.isDmg ? "update.dmg" : "update.zip")
        Updater.download(
            info,
            to: dest,
            onProgress: { [weak self] got, total in
                DispatchQueue.main.async {
                    guard let self = self, !self.cancelled else { return }
                    if total > 0 {
                        let pct = min(100.0, Double(got) * 100.0 / Double(total))
                        self.progressBar.isIndeterminate = false
                        self.progressBar.doubleValue = pct
                        self.statusLabel.stringValue = String(
                            format: "Downloading... %@ / %@ (%.0f%%)",
                            Updater.formatSize(got),
                            Updater.formatSize(total),
                            pct
                        )
                    } else {
                        self.progressBar.isIndeterminate = true
                        self.progressBar.startAnimation(nil)
                        self.statusLabel.stringValue = "Downloading... \(Updater.formatSize(got))"
                    }
                }
            },
            isCancelled: { [weak self] in
                self?.cancelled ?? true
            },
            completion: { [weak self] result in
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    switch result {
                    case .success(let url):
                        self.statusLabel.textColor = Palette.current.blue
                        self.statusLabel.stringValue = "Installing update and restarting..."
                        DispatchQueue.global(qos: .userInitiated).async {
                            do {
                                try Updater.installAndRelaunch(archiveURL: url, isDmg: self.info.isDmg)
                                DispatchQueue.main.async {
                                    NSApp.terminate(nil)
                                }
                            } catch {
                                try? FileManager.default.removeItem(at: dlDir)
                                DispatchQueue.main.async {
                                    self.downloading = false
                                    self.installBtn.isEnabled = true
                                    self.laterBtn.title = "Close"
                                    self.progressBar.isHidden = true
                                    self.statusLabel.textColor = Palette.current.red
                                    self.statusLabel.stringValue = error.localizedDescription
                                }
                            }
                        }
                    case .failure(let err):
                        try? FileManager.default.removeItem(at: dlDir)
                        self.downloading = false
                        self.installBtn.isEnabled = true
                        self.laterBtn.title = "Close"
                        self.progressBar.isHidden = true
                        if self.cancelled {
                            self.window.close()
                        } else {
                            self.statusLabel.textColor = Palette.current.red
                            self.statusLabel.stringValue = "Download failed: \(err.localizedDescription)"
                        }
                    }
                }
            }
        )
    }

    @objc private func laterClicked() {
        if downloading {
            cancelled = true
        } else {
            window.close()
        }
    }

    func windowWillClose(_ notification: Notification) {
        if downloading {
            cancelled = true
        }
    }
}
