// main.swift - Entry point & menu bar app delegate for TOTP Codes Tray (macOS)
//
// Features:
// - Monochrome template "2FA" NSStatusItem icon (auto-matches light/dark menu bar)
// - Left-click toggles floating popup; right-click opens full native context menu
// - Global shortcut via Carbon RegisterEventHotKey (default: Ctrl+Cmd+T, no Accessibility needed)
// - Single-instance Unix socket IPC (--show / --toggle)
// - Keychain-backed encrypted storage (+ 0600 keyfile fallback)
// - Quick camera QR scan, Import (screen/camera/file/clipboard/URLs), Export
// - Light / dark theme toggle, LaunchAgent Start at login, GitHub auto-updater
// - Standard Edit main menu so Cmd+C / Cmd+V / Cmd+X / Cmd+A / Cmd+Z work in every dialog

import AppKit
import Foundation

// MARK: - Headless CLI Flags

private func handleCLIEarly(_ args: [String]) -> (importDir: String?, openOnStart: Bool) {
    var importDir: String?
    var openOnStart = false
    var i = 0
    while i < args.count {
        let arg = args[i]
        switch arg {
        case "--version", "-v":
            print(AppConfig.appVersion)
            exit(0)
        case "--help", "-h":
            print("""
            \(AppConfig.appName) \(AppConfig.appVersion) (macOS)
            Usage:
              --show                 Open the codes popup (signals running instance if present)
              --toggle               Toggle the codes popup (signals running instance if present)
              --import <dir>         Import legacy ~/.totp-style key files from <dir>
              --autostart <on|off>   Enable or disable LaunchAgent autostart at login
              --write-icons <dir>    Write badge and tray PNG icons to <dir>
              --write-iconset <dir>  Write .iconset PNGs to <dir> (for iconutil)
              --version              Print version and exit
            """)
            exit(0)
        case "--write-icons":
            guard i + 1 < args.count else { fputs("Missing directory for --write-icons\n", stderr); exit(1) }
            do {
                try Art.writeIcons(to: URL(fileURLWithPath: args[i + 1], isDirectory: true))
                exit(0)
            } catch {
                fputs("Failed to write icons: \(error.localizedDescription)\n", stderr)
                exit(1)
            }
        case "--write-iconset":
            guard i + 1 < args.count else { fputs("Missing directory for --write-iconset\n", stderr); exit(1) }
            do {
                try Art.writeIconset(to: URL(fileURLWithPath: args[i + 1], isDirectory: true))
                exit(0)
            } catch {
                fputs("Failed to write iconset: \(error.localizedDescription)\n", stderr)
                exit(1)
            }
        case "--autostart":
            guard i + 1 < args.count else { fputs("Missing on|off for --autostart\n", stderr); exit(1) }
            Startup.set(args[i + 1].lowercased() == "on")
            exit(0)
        case "--import":
            if i + 1 < args.count {
                importDir = args[i + 1]
                i += 1
            }
        case "--show":
            if SingleInstanceIPC.send("SHOW") { exit(0) }
            openOnStart = true
        case "--toggle":
            if SingleInstanceIPC.send("TOGGLE") { exit(0) }
            openOnStart = true
        default:
            break
        }
        i += 1
    }
    return (importDir, openOnStart)
}

// MARK: - App Delegate

final class AppDelegate: NSObject, NSApplicationDelegate {
    private let importDir: String?
    private let openOnStart: Bool
    private let ipc: SingleInstanceServer

    private var accounts: [Account] = []
    private var statusItem: NSStatusItem!
    private var contextMenu: NSMenu!
    private var menuShortcutItem: NSMenuItem!
    private var menuDarkItem: NSMenuItem!
    private var menuAutoItem: NSMenuItem!
    private var menuUpdateItem: NSMenuItem!

    private var popup: PopupController!
    private var hotKeyManager: HotKeyManager!
    private var availableUpdate: UpdateInfo?
    private var checkingUpdate = false
    private var updateTimer: Timer?
    private var copyIconTimer: Timer?
    private var copyAnimStart: TimeInterval = 0
    private var lastCopyFrame = -1
    private var trayFadeImages: [NSImage] = []
    private var lastMenuBarLight: Bool?
    private static let copyIconDuration: TimeInterval = 3.0
    private static let copyIconHoldFrac: Double = 0.35
    private static let copyIconFrames = 48

    private var activeImport: ImportWindowController?
    private var activeExport: ExportWindowController?
    private var activeCamera: CameraQrWindowController?
    private var activeShortcut: ShortcutWindowController?
    private var activeUpdate: UpdateWindowController?

    init(importDir: String?, openOnStart: Bool, ipc: SingleInstanceServer) {
        self.importDir = importDir
        self.openOnStart = openOnStart
        self.ipc = ipc
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        NSApp.applicationIconImage = Art.badgeImage(size: 512)
        setupEditMenu()

        Settings.load()
        if !Settings.exists {
            Settings.save()
        }

        let firstStore = !FileManager.default.fileExists(atPath: AppPaths.storeFile().path)
        accounts = Store.load()
        var imported = 0
        if firstStore {
            imported += Store.importLegacyDir(&accounts, directory: AppPaths.legacyDir())
        }
        if let dir = importDir {
            imported += Store.importLegacyDir(&accounts, directory: URL(fileURLWithPath: dir, isDirectory: true))
        }
        if imported > 0 {
            try? Store.save(accounts)
        }

        popup = PopupController(
            accountsProvider: { [weak self] in self?.accounts ?? [] },
            onAccountsChanged: { [weak self] updated in
                try Store.save(updated)
                self?.accounts = updated
            },
            onImport: { [weak self] in self?.openImportDialog() },
            onExport: { [weak self] in self?.openExportDialog() },
            onCameraScan: { [weak self] in self?.openQuickCameraScan() },
            onUpdate: { [weak self] in
                guard let self = self, let info = self.availableUpdate else { return }
                self.openUpdateDialog(info)
            },
            onCopied: { [weak self] name in
                self?.showCopiedFeedback(accountName: name)
            }
        )

        hotKeyManager = HotKeyManager { [weak self] in
            self?.handleHotkey()
        }
        hotKeyManager.apply(ShortcutSpec.parse(Settings.shortcut))

        buildStatusItem()
        updateMenuStates()

        if Store.locked || Store.loadError != nil {
            let msg = Store.loadError ?? "Store is locked; saving is paused to protect existing accounts."
            DispatchQueue.main.async { [weak self] in
                self?.popup.showStatusMessage(msg, isError: true, anchorButton: self?.statusItem.button)
            }
        } else if !Store.unreadableLines.isEmpty {
            let n = Store.unreadableLines.count
            DispatchQueue.main.async { [weak self] in
                self?.popup.showStatusMessage("\(n) entry(ies) unreadable; preserved on disk.", isError: true, anchorButton: self?.statusItem.button)
            }
        } else if openOnStart {
            DispatchQueue.main.async { [weak self] in
                self?.popup.show(anchorButton: self?.statusItem.button)
            }
        }

        // Background update check 15s after launch, then every 12h
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in
            self?.checkForUpdates(manual: false)
        }
        updateTimer = Timer.scheduledTimer(withTimeInterval: 12 * 3600, repeats: true) { [weak self] _ in
            self?.checkForUpdates(manual: false)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        copyIconTimer?.invalidate()
        copyIconTimer = nil
        updateTimer?.invalidate()
        hotKeyManager?.unregister()
        ipc.close()
    }

    func handleIPCCommand(_ cmd: String) {
        if cmd == "TOGGLE" {
            popup.toggle(anchorButton: statusItem.button)
        } else if cmd == "SHOW" {
            popup.show(anchorButton: statusItem.button)
        }
    }

    private func setupEditMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit \(AppConfig.appName)", action: #selector(quitApp), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        NSApp.mainMenu = mainMenu
    }

    private func isMenuBarLight() -> Bool {
        if let match = statusItem?.button?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) {
            return match == .aqua
        }
        return false
    }

    private static func copyClipAlpha(t: Double) -> Double {
        if t <= copyIconHoldFrac { return 1.0 }
        let p = max(0.0, min(1.0, (t - copyIconHoldFrac) / (1.0 - copyIconHoldFrac)))
        return 1.0 - p * p * (3.0 - 2.0 * p)
    }

    private func rebuildTrayFadeImages(lightBar: Bool) {
        let resting = trayFadeImages.first ?? Art.menuBarTemplateImage()
        var frames: [NSImage] = [resting]
        frames.reserveCapacity(Self.copyIconFrames + 1)
        for step in 1...Self.copyIconFrames {
            let t = Double(step - 1) / Double(Self.copyIconFrames)
            frames.append(
                Art.menuBarCopyFrameImage(
                    lightPanel: lightBar,
                    t: t,
                    clipAlpha: Self.copyClipAlpha(t: t)
                )
            )
        }
        trayFadeImages = frames
        lastMenuBarLight = lightBar
    }

    private func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let resting = Art.menuBarTemplateImage()
        trayFadeImages = [resting]
        if let btn = statusItem.button {
            btn.image = resting
            btn.imagePosition = .imageOnly
            btn.toolTip = AppConfig.appName
            btn.target = self
            btn.action = #selector(statusItemClicked(_:))
            btn.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        rebuildTrayFadeImages(lightBar: isMenuBarLight())

        contextMenu = NSMenu()
        contextMenu.addItem(makeMenuItem("Open codes", action: #selector(openCodes)))
        contextMenu.addItem(makeMenuItem("Import accounts (URL / QR)...", action: #selector(menuImport)))
        contextMenu.addItem(makeMenuItem("Export accounts...", action: #selector(menuExport)))

        menuShortcutItem = makeMenuItem("Shortcut...", action: #selector(menuShortcut))
        contextMenu.addItem(menuShortcutItem)

        menuDarkItem = makeMenuItem("Dark theme", action: #selector(menuToggleDark))
        contextMenu.addItem(menuDarkItem)

        menuAutoItem = makeMenuItem("Start at login", action: #selector(menuToggleAuto))
        contextMenu.addItem(menuAutoItem)

        menuUpdateItem = makeMenuItem("Check for updates...", action: #selector(menuCheckUpdate))
        contextMenu.addItem(menuUpdateItem)

        contextMenu.addItem(NSMenuItem.separator())
        contextMenu.addItem(makeMenuItem("Quit", action: #selector(quitApp)))
    }

    private func showCopiedFeedback(accountName: String) {
        let lightBar = isMenuBarLight()
        if trayFadeImages.count < 2 || lastMenuBarLight != lightBar {
            rebuildTrayFadeImages(lightBar: lightBar)
        }
        guard trayFadeImages.count >= 2 else { return }
        copyIconTimer?.invalidate()
        copyAnimStart = ProcessInfo.processInfo.systemUptime
        lastCopyFrame = 1
        statusItem.button?.image = trayFadeImages[1]
        statusItem.button?.toolTip = "Copied \(accountName)"
        copyIconTimer = Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [weak self] _ in
            self?.tickCopyIcon()
        }
    }

    private func tickCopyIcon() {
        let elapsed = ProcessInfo.processInfo.systemUptime - copyAnimStart
        let t = elapsed / Self.copyIconDuration
        if t >= 1.0 {
            copyIconTimer?.invalidate()
            copyIconTimer = nil
            lastCopyFrame = -1
            statusItem.button?.image = trayFadeImages.first
            statusItem.button?.toolTip = AppConfig.appName
            return
        }
        let idx = max(1, min(Self.copyIconFrames, 1 + Int(t * Double(Self.copyIconFrames))))
        if idx != lastCopyFrame {
            lastCopyFrame = idx
            statusItem.button?.image = trayFadeImages[idx]
        }
    }

    private func makeMenuItem(_ title: String, action: Selector) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        return item
    }

    private func updateMenuStates() {
        let spec = ShortcutSpec.parse(Settings.shortcut)
        if spec.isValid {
            menuShortcutItem.title = "Shortcut... (\(spec.menuCompact()))"
        } else {
            menuShortcutItem.title = "Shortcut... (disabled)"
        }
        menuDarkItem.state = Settings.dark ? .on : .off
        menuAutoItem.state = Startup.isOn() ? .on : .off
        if let upd = availableUpdate {
            menuUpdateItem.title = "Update available (\(Updater.formatVersion(upd.remoteVersion)))..."
        } else {
            menuUpdateItem.title = "Check for updates..."
        }
    }

    @objc private func statusItemClicked(_ sender: NSStatusBarButton) {
        let event = NSApp.currentEvent
        let isRightClick = event?.type == .rightMouseUp
            || (event?.type == .leftMouseUp && event?.modifierFlags.contains(.control) == true)
        if isRightClick {
            popup.hide(restoreFocus: false)
            updateMenuStates()
            statusItem.menu = contextMenu
            statusItem.button?.performClick(nil)
            statusItem.menu = nil
            return
        }
        // Avoid instant re-open right after global click monitor dismissed the popup
        if !popup.isVisible && ProcessInfo.processInfo.systemUptime - popup.lastHideTime < 0.2 {
            return
        }
        popup.toggle(anchorButton: statusItem.button)
    }

    private func handleHotkey() {
        popup.toggle(anchorButton: statusItem.button)
    }

    @objc private func openCodes() {
        popup.show(anchorButton: statusItem.button)
    }

    @objc private func menuImport() {
        openImportDialog()
    }

    @objc private func menuExport() {
        openExportDialog()
    }

    @objc private func menuShortcut() {
        openShortcutDialog()
    }

    @objc private func menuToggleDark() {
        Settings.dark.toggle()
        Settings.save()
        menuDarkItem.state = Settings.dark ? .on : .off
        popup.applyTheme()
    }

    @objc private func menuToggleAuto() {
        let next = !Startup.isOn()
        Startup.set(next)
        menuAutoItem.state = Startup.isOn() ? .on : .off
    }

    @objc private func menuCheckUpdate() {
        if let upd = availableUpdate {
            openUpdateDialog(upd)
        } else {
            checkForUpdates(manual: true)
        }
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

    private func openImportDialog() {
        if let existing = activeImport {
            activateApp()
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        let ctrl = ImportWindowController(accounts: accounts) { [weak self] added in
            guard let self = self else { return }
            self.activeImport = nil
            self.accounts = Store.load()
            self.popup.refreshAfterImport(added: added, anchorButton: self.statusItem.button)
        }
        activeImport = ctrl
        ctrl.show()
        // Clear reference when closed without importing
        var closeObserver: NSObjectProtocol?
        closeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification,
            object: ctrl.window,
            queue: .main
        ) { [weak self] _ in
            if let obs = closeObserver {
                NotificationCenter.default.removeObserver(obs)
                closeObserver = nil
            }
            self?.activeImport = nil
        }
    }

    private func openExportDialog() {
        if let existing = activeExport {
            activateApp()
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        let ctrl = ExportWindowController(accounts: accounts)
        activeExport = ctrl
        ctrl.show()
        var closeObserver: NSObjectProtocol?
        closeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification,
            object: ctrl.window,
            queue: .main
        ) { [weak self] _ in
            if let obs = closeObserver {
                NotificationCenter.default.removeObserver(obs)
                closeObserver = nil
            }
            self?.activeExport = nil
        }
    }

    private func openQuickCameraScan() {
        if let existing = activeCamera {
            activateApp()
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        let ctrl = CameraQrWindowController { [weak self] payload in
            guard let self = self else { return }
            self.activeCamera = nil
            guard let payload = payload else { return }
            let batch = OtpImport.parseText(payload, existing: self.accounts)
            if !batch.ready.isEmpty {
                var updated = self.accounts
                updated.append(contentsOf: batch.ready)
                do {
                    try Store.save(updated)
                    self.accounts = updated
                    let singleName = batch.ready.count == 1 ? batch.ready[0].name : nil
                    self.popup.refreshAfterImport(
                        added: batch.ready.count,
                        singleName: singleName,
                        anchorButton: self.statusItem.button
                    )
                } catch {
                    self.popup.showStatusMessage("Could not save account.", isError: true, anchorButton: self.statusItem.button)
                }
            } else if batch.duplicates > 0 {
                self.popup.showStatusMessage("Account already exists.", isError: false, anchorButton: self.statusItem.button)
            } else {
                self.popup.showStatusMessage("QR code is not a supported TOTP link.", isError: true, anchorButton: self.statusItem.button)
            }
        }
        activeCamera = ctrl
        ctrl.show()
    }

    private func openShortcutDialog() {
        if let existing = activeShortcut {
            activateApp()
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        hotKeyManager.pause()
        let current = ShortcutSpec.parse(Settings.shortcut)
        let ctrl = ShortcutWindowController(
            current: current,
            onSave: { [weak self] newSpec in
                guard let self = self else { return }
                Settings.shortcut = newSpec.toString()
                Settings.save()
                if newSpec.isValid {
                    let ok = self.hotKeyManager.apply(newSpec)
                    if !ok {
                        self.showAlert(
                            title: "Shortcut Unavailable",
                            message: "Could not register \(newSpec.display()). It may already be in use by another app or macOS."
                        )
                    }
                } else {
                    self.hotKeyManager.unregister()
                }
                self.updateMenuStates()
            },
            onClose: { [weak self] in
                self?.activeShortcut = nil
                self?.hotKeyManager.resume()
            }
        )
        activeShortcut = ctrl
        ctrl.show()
    }

    private func openUpdateDialog(_ info: UpdateInfo) {
        if let existing = activeUpdate {
            activateApp()
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        let ctrl = UpdateWindowController(info: info)
        activeUpdate = ctrl
        ctrl.show()
        var closeObserver: NSObjectProtocol?
        closeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification,
            object: ctrl.window,
            queue: .main
        ) { [weak self] _ in
            if let obs = closeObserver {
                NotificationCenter.default.removeObserver(obs)
                closeObserver = nil
            }
            self?.activeUpdate = nil
        }
    }

    private func checkForUpdates(manual: Bool) {
        guard !checkingUpdate else { return }
        checkingUpdate = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            var result: UpdateInfo?
            var err: Error?
            do {
                result = try Updater.checkForUpdate()
            } catch {
                err = error
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.checkingUpdate = false
                if let err = err {
                    if manual {
                        self.showAlert(title: "Update Check Failed", message: err.localizedDescription)
                    }
                    return
                }
                if let info = result {
                    self.availableUpdate = info
                    self.popup.setUpdateAvailable(info.remoteVersion)
                    self.updateMenuStates()
                    if manual {
                        self.openUpdateDialog(info)
                    }
                } else if manual {
                    self.availableUpdate = nil
                    self.popup.setUpdateAvailable(nil)
                    self.updateMenuStates()
                    let cur = Updater.formatVersion(Updater.currentVersion())
                    self.showAlert(title: "Up to Date", message: "You're running the latest version (\(cur)).")
                }
            }
        }
    }

    private func showAlert(title: String, message: String) {
        activateApp()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = .informational
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }
}

// MARK: - Bootstrap

let cli = handleCLIEarly(Array(CommandLine.arguments.dropFirst()))

var delegateRef: AppDelegate?
let ipcServer = SingleInstanceServer { cmd in
    delegateRef?.handleIPCCommand(cmd)
}

if !ipcServer.tryAcquire() {
    if cli.openOnStart {
        _ = SingleInstanceIPC.send("SHOW")
    }
    exit(0)
}

let app = NSApplication.shared
let delegate = AppDelegate(importDir: cli.importDir, openOnStart: cli.openOnStart, ipc: ipcServer)
delegateRef = delegate
app.delegate = delegate
app.run()
