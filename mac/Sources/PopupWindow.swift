// PopupWindow.swift - 278px floating menu bar popup for TOTP Codes Tray (macOS)
//
// Matches the exact visual design and keyboard workflow of TotpTray.cs and linux/totp_tray.py:
// - Persistent top header bar: right-aligned Import & Export vector-glyph buttons,
//   with blue Update button prepended left when an update is available
// - Owner-drawn CodeListView (62px rows, alternating shading, selection highlight,
//   bold grouped 6-digit codes, scroll thumb, hover cursor)
// - Owner-drawn CountdownStripView (seamless 3px bar, blue -> red <= 5s, firework sparkles,
//   centered bold seconds timer)
// - Inline Add account footer with quick QR camera viewfinder icon button
// - Keyboard nav: Up/Down wrap-around, Home/End, Enter copy+close+restore, Esc close+restore

import AppKit
import Foundation

// MARK: - Custom Vector Glyph Header Buttons

final class HeaderActionButton: NSButton {
    enum Kind { case importGlyph, exportGlyph }

    let kind: Kind
    let labelText: String
    private var hovering = false
    private var tracking: NSTrackingArea?

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { isEnabled && !isHidden }

    init(kind: Kind, title: String, tooltip: String, target: AnyObject?, action: Selector?) {
        self.kind = kind
        self.labelText = title
        super.init(frame: .zero)
        self.toolTip = tooltip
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

    required init?(coder: NSCoder) { fatalError("init(coder:) not implemented") }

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
        let pal = Palette.current
        if hovering {
            let bgPath = NSBezierPath(roundedRect: bounds, xRadius: 3, yRadius: 3)
            pal.sel.setFill()
            bgPath.fill()
        }

        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 12, weight: .semibold),
            .foregroundColor: pal.blue,
        ]
        let s = labelText as NSString
        let sz = s.size(withAttributes: attrs)
        let glyphW: CGFloat = 14
        let gap: CGFloat = 5
        let totalW = glyphW + gap + sz.width
        let x0 = (bounds.width - totalW) / 2.0
        let cx = x0 + glyphW / 2.0
        let cy = bounds.height / 2.0

        pal.blue.setStroke()
        let p = NSBezierPath()
        p.lineWidth = 1.5
        p.lineCapStyle = .round
        p.lineJoinStyle = .round
        if kind == .importGlyph {
            p.move(to: NSPoint(x: cx, y: cy - 5))
            p.line(to: NSPoint(x: cx, y: cy + 2))
            p.move(to: NSPoint(x: cx - 3, y: cy - 1))
            p.line(to: NSPoint(x: cx, y: cy + 2))
            p.line(to: NSPoint(x: cx + 3, y: cy - 1))
            p.move(to: NSPoint(x: cx - 5, y: cy + 2))
            p.line(to: NSPoint(x: cx - 5, y: cy + 5))
            p.line(to: NSPoint(x: cx + 5, y: cy + 5))
            p.line(to: NSPoint(x: cx + 5, y: cy + 2))
        } else {
            p.move(to: NSPoint(x: cx - 1, y: cy - 4))
            p.line(to: NSPoint(x: cx - 5, y: cy - 4))
            p.line(to: NSPoint(x: cx - 5, y: cy + 5))
            p.line(to: NSPoint(x: cx + 4, y: cy + 5))
            p.line(to: NSPoint(x: cx + 4, y: cy + 1))
            p.move(to: NSPoint(x: cx - 1, y: cy + 1))
            p.line(to: NSPoint(x: cx + 5, y: cy - 5))
            p.move(to: NSPoint(x: cx + 1, y: cy - 5))
            p.line(to: NSPoint(x: cx + 5, y: cy - 5))
            p.line(to: NSPoint(x: cx + 5, y: cy - 1))
        }
        p.stroke()

        s.draw(at: NSPoint(x: x0 + glyphW + gap, y: (bounds.height - sz.height) / 2.0), withAttributes: attrs)

        if window?.firstResponder === self {
            let ring = NSBezierPath(roundedRect: bounds.insetBy(dx: 1.5, dy: 1.5), xRadius: 3, yRadius: 3)
            ring.lineWidth = 1.5
            let pattern: [CGFloat] = [2, 2]
            ring.setLineDash(pattern, count: 2, phase: 0)
            pal.blue.setStroke()
            ring.stroke()
        }
    }
}

final class QrScanIconButton: NSButton {
    private var hovering = false
    private var tracking: NSTrackingArea?

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { isEnabled && !isHidden }

    init(tooltip: String, target: AnyObject?, action: Selector?) {
        super.init(frame: .zero)
        self.toolTip = tooltip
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

    required init?(coder: NSCoder) { fatalError("init(coder:) not implemented") }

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
        let pal = Palette.current
        if hovering {
            let bgPath = NSBezierPath(roundedRect: bounds, xRadius: 3, yRadius: 3)
            pal.sel.setFill()
            bgPath.fill()
        }
        let cx = bounds.width / 2.0
        let cy = bounds.height / 2.0
        let o: CGFloat = 8.0
        let arm: CGFloat = 4.0

        pal.blue.setStroke()
        pal.blue.setFill()
        let p = NSBezierPath()
        p.lineWidth = 1.6
        p.lineCapStyle = .round
        p.lineJoinStyle = .round
        p.move(to: NSPoint(x: cx - o, y: cy - o + arm)); p.line(to: NSPoint(x: cx - o, y: cy - o)); p.line(to: NSPoint(x: cx - o + arm, y: cy - o))
        p.move(to: NSPoint(x: cx + o - arm, y: cy - o)); p.line(to: NSPoint(x: cx + o, y: cy - o)); p.line(to: NSPoint(x: cx + o, y: cy - o + arm))
        p.move(to: NSPoint(x: cx - o, y: cy + o - arm)); p.line(to: NSPoint(x: cx - o, y: cy + o)); p.line(to: NSPoint(x: cx - o + arm, y: cy + o))
        p.move(to: NSPoint(x: cx + o - arm, y: cy + o)); p.line(to: NSPoint(x: cx + o, y: cy + o)); p.line(to: NSPoint(x: cx + o, y: cy + o - arm))
        p.stroke()

        NSRect(x: cx - 5, y: cy - 5, width: 4, height: 4).fill()
        NSRect(x: cx + 1, y: cy - 5, width: 4, height: 4).fill()
        NSRect(x: cx - 5, y: cy + 1, width: 4, height: 4).fill()
        NSRect(x: cx + 1, y: cy + 1, width: 2, height: 2).fill()
        NSRect(x: cx + 3, y: cy + 3, width: 2, height: 2).fill()

        if window?.firstResponder === self {
            let ring = NSBezierPath(roundedRect: bounds.insetBy(dx: 1.5, dy: 1.5), xRadius: 3, yRadius: 3)
            ring.lineWidth = 1.5
            let pattern: [CGFloat] = [2, 2]
            ring.setLineDash(pattern, count: 2, phase: 0)
            pal.blue.setStroke()
            ring.stroke()
        }
    }
}

// MARK: - Owner-Drawn Code List

final class CodeListView: NSView {
    static let rowW: CGFloat = 278
    static let rowH: CGFloat = 62
    private static let copiedIconDuration: TimeInterval = 5.0
    private static let copiedIconSize: CGFloat = 20
    private static let deleteIconSize: CGFloat = 20
    private static let iconGap: CGFloat = 6
    private static let iconRightMargin: CGFloat = 14
    private static let hoverAnimSec: TimeInterval = 0.18

    var accountsProvider: () -> [Account]
    var onActivate: (Account) -> Void
    var onDelete: ((Account) -> Void)?
    var onContextMenu: ((Account, NSEvent) -> Void)?
    var onUserClick: (() -> Void)?
    var selected: Int = -1
    var scrollOffset: CGFloat = 0
    private(set) var isContextMenuOpen = false
    private var tracking: NSTrackingArea?
    private weak var copiedAccount: Account?
    private var copiedUntil: TimeInterval = 0
    private weak var hoveredAccount: Account?
    private var hoverOnDelete = false
    private var reveal: [ObjectIdentifier: CGFloat] = [:]
    private var lastAnimTime: TimeInterval = ProcessInfo.processInfo.systemUptime
    private var lastPointer: NSPoint?
    private lazy var copiedIconLight: NSImage = Art.clipboardImage(size: Int(Self.copiedIconSize), darkBackground: true)
    private lazy var copiedIconDark: NSImage = Art.clipboardImage(size: Int(Self.copiedIconSize), darkBackground: false)

    func setContextMenuOpen(_ open: Bool) {
        isContextMenuOpen = open
    }

    func markCopied(_ acc: Account) {
        copiedAccount = acc
        copiedUntil = ProcessInfo.processInfo.systemUptime + Self.copiedIconDuration
        needsDisplay = true
    }

    func clearCopiedIfSame(_ acc: Account) {
        if let c = copiedAccount, c === acc {
            copiedAccount = nil
            copiedUntil = 0
            needsDisplay = true
        }
    }

    func removeRevealState(_ acc: Account) {
        var changed = reveal.removeValue(forKey: ObjectIdentifier(acc)) != nil
        if let h = hoveredAccount, h === acc {
            hoveredAccount = nil
            hoverOnDelete = false
            toolTip = nil
            changed = true
        }
        if changed { needsDisplay = true }
    }

    func resetHover() {
        guard hoveredAccount != nil || hoverOnDelete else { return }
        hoveredAccount = nil
        hoverOnDelete = false
        lastPointer = nil
        toolTip = nil
        NSCursor.arrow.set()
        needsDisplay = true
    }

    private static func easeOutCubic(_ t: CGFloat) -> CGFloat {
        let inv = 1.0 - t
        return 1.0 - inv * inv * inv
    }

    private func trashHitContains(point p: NSPoint, rowY: CGFloat) -> Bool {
        let hx0 = Self.rowW - Self.iconRightMargin - Self.deleteIconSize - 6
        let hy0 = rowY + (Self.rowH - 32) / 2.0
        return p.x >= hx0 && p.x <= hx0 + Self.deleteIconSize + 12 && p.y >= hy0 && p.y <= hy0 + 32
    }

    private func updateHoverAt(_ p: NSPoint) {
        lastPointer = p
        let accs = accountsProvider()
        let idx = Int((p.y + scrollOffset) / Self.rowH)
        let nextAcc: Account? = (idx >= 0 && idx < accs.count) ? accs[idx] : nil
        let nextDel: Bool = (nextAcc != nil) && trashHitContains(point: p, rowY: CGFloat(idx) * Self.rowH - scrollOffset)
        let changed = (nextAcc !== hoveredAccount) || (nextDel != hoverOnDelete)
        hoveredAccount = nextAcc
        hoverOnDelete = nextDel
        if nextAcc != nil {
            NSCursor.pointingHand.set()
        } else {
            NSCursor.arrow.set()
        }
        toolTip = nextDel ? "Delete account" : nil
        if changed { needsDisplay = true }
    }

    func tickAnimation() {
        let now = ProcessInfo.processInfo.systemUptime
        var dt = now - lastAnimTime
        lastAnimTime = now
        if dt <= 0 || dt > 0.25 { dt = 0.045 }
        let step = CGFloat(dt / Self.hoverAnimSec)
        var changed = false
        let targetId = hoveredAccount.map { ObjectIdentifier($0) }
        if let tid = targetId, reveal[tid] == nil {
            reveal[tid] = 0
        }
        if !reveal.isEmpty {
            let liveIds = Set(accountsProvider().map { ObjectIdentifier($0) })
            for key in Array(reveal.keys) {
                if !liveIds.contains(key) {
                    reveal.removeValue(forKey: key)
                    changed = true
                    continue
                }
                let cur = reveal[key] ?? 0
                if key == targetId {
                    if cur < 1.0 {
                        reveal[key] = min(1.0, cur + step)
                        changed = true
                    }
                } else {
                    let nxt = cur - step
                    if nxt <= 0 {
                        reveal.removeValue(forKey: key)
                    } else {
                        reveal[key] = nxt
                    }
                    changed = true
                }
            }
        }
        if changed { needsDisplay = true }
    }

    func checkCopyExpired() {
        if copiedAccount != nil && ProcessInfo.processInfo.systemUptime >= copiedUntil {
            copiedAccount = nil
            copiedUntil = 0
            needsDisplay = true
        }
    }

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }

    init(accountsProvider: @escaping () -> [Account], onActivate: @escaping (Account) -> Void) {
        self.accountsProvider = accountsProvider
        self.onActivate = onActivate
        super.init(frame: .zero)
        if #available(macOS 14.0, *) { clipsToBounds = true }
        let accs = accountsProvider()
        self.selected = accs.isEmpty ? -1 : 0
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) not implemented") }

    private func maxScroll(viewportHeight: CGFloat? = nil) -> CGFloat {
        let h = viewportHeight ?? bounds.height
        return max(0, CGFloat(accountsProvider().count) * Self.rowH - h)
    }

    private func clampScroll(viewportHeight: CGFloat? = nil) {
        let m = maxScroll(viewportHeight: viewportHeight)
        if scrollOffset < 0 { scrollOffset = 0 }
        else if scrollOffset > m { scrollOffset = m }
    }

    private func ensureVisible(_ idx: Int, viewportHeight: CGFloat? = nil) {
        let accs = accountsProvider()
        guard idx >= 0, idx < accs.count else { return }
        let h = viewportHeight ?? bounds.height
        let top = CGFloat(idx) * Self.rowH
        let bottom = top + Self.rowH
        if top < scrollOffset {
            scrollOffset = top
        } else if h > 0 && bottom > scrollOffset + h {
            scrollOffset = bottom - h
        }
        clampScroll(viewportHeight: viewportHeight)
    }

    func selectRow(_ idx: Int, viewportHeight: CGFloat? = nil) {
        let accs = accountsProvider()
        if accs.isEmpty {
            selected = -1
            scrollOffset = 0
            needsDisplay = true
            return
        }
        let clamped = max(0, min(accs.count - 1, idx))
        selected = clamped
        ensureVisible(clamped, viewportHeight: viewportHeight)
        needsDisplay = true
    }

    func activateSelected() {
        let accs = accountsProvider()
        if selected >= 0 && selected < accs.count {
            onActivate(accs[selected])
        }
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let t = tracking { removeTrackingArea(t) }
        let t = NSTrackingArea(rect: bounds, options: [.mouseMoved, .mouseEnteredAndExited, .activeAlways], owner: self, userInfo: nil)
        addTrackingArea(t)
        tracking = t
    }

    override func mouseMoved(with event: NSEvent) {
        let p = convert(event.locationInWindow, from: nil)
        updateHoverAt(p)
    }

    override func mouseExited(with event: NSEvent) {
        resetHover()
    }

    override func mouseDown(with event: NSEvent) {
        let p = convert(event.locationInWindow, from: nil)
        let accs = accountsProvider()
        let idx = Int((p.y + scrollOffset) / Self.rowH)
        if idx >= 0 && idx < accs.count {
            let acc = accs[idx]
            if trashHitContains(point: p, rowY: CGFloat(idx) * Self.rowH - scrollOffset) {
                onUserClick?()
                onDelete?(acc)
                return
            }
            onUserClick?()
            window?.makeFirstResponder(self)
            selectRow(idx)
            activateSelected()
        }
    }

    override func rightMouseDown(with event: NSEvent) {
        let p = convert(event.locationInWindow, from: nil)
        let accs = accountsProvider()
        let idx = Int((p.y + scrollOffset) / Self.rowH)
        if idx >= 0 && idx < accs.count {
            onUserClick?()
            window?.makeFirstResponder(self)
            selectRow(idx)
            onContextMenu?(accs[idx], event)
        }
    }

    override func scrollWheel(with event: NSEvent) {
        guard maxScroll() > 0 else { return }
        let delta = event.hasPreciseScrollingDeltas ? event.scrollingDeltaY : event.scrollingDeltaY * 18.0
        scrollOffset -= delta
        clampScroll()
        if let p = lastPointer {
            updateHoverAt(p)
        }
        needsDisplay = true
    }

    private static func drawTrashIcon(x: CGFloat, y: CGFloat, size: CGFloat, color: NSColor, alpha: CGFloat) {
        let cx = x + size / 2.0
        let cy = y + size / 2.0
        color.withAlphaComponent(alpha).setStroke()
        let p = NSBezierPath()
        p.lineWidth = 1.6
        p.lineCapStyle = .round
        p.lineJoinStyle = .round
        // Lid handle
        p.move(to: NSPoint(x: cx - 2.5, y: cy - 4.0))
        p.line(to: NSPoint(x: cx - 2.5, y: cy - 6.5))
        p.line(to: NSPoint(x: cx + 2.5, y: cy - 6.5))
        p.line(to: NSPoint(x: cx + 2.5, y: cy - 4.0))
        // Lid line
        p.move(to: NSPoint(x: cx - 6.0, y: cy - 4.0))
        p.line(to: NSPoint(x: cx + 6.0, y: cy - 4.0))
        // Tapered bin body
        p.move(to: NSPoint(x: cx - 4.5, y: cy - 4.0))
        p.line(to: NSPoint(x: cx - 3.8, y: cy + 6.0))
        p.line(to: NSPoint(x: cx + 3.8, y: cy + 6.0))
        p.line(to: NSPoint(x: cx + 4.5, y: cy - 4.0))
        // Inner ribs
        p.move(to: NSPoint(x: cx - 1.6, y: cy - 1.2))
        p.line(to: NSPoint(x: cx - 1.6, y: cy + 3.6))
        p.move(to: NSPoint(x: cx + 1.6, y: cy - 1.2))
        p.line(to: NSPoint(x: cx + 1.6, y: cy + 3.6))
        p.stroke()
    }

    private static func groupCode(_ code: String) -> String {
        guard code.count == 6 else { return code }
        let mid = code.index(code.startIndex, offsetBy: 3)
        return "\(code[..<mid]) \(code[mid...])"
    }

    override func draw(_ dirtyRect: NSRect) {
        let pal = Palette.current
        pal.bg.setFill()
        bounds.fill()

        let accs = accountsProvider()
        if accs.isEmpty {
            let pStyle = NSMutableParagraphStyle()
            pStyle.alignment = .center
            let attrs: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: 13.5),
                .foregroundColor: pal.muted,
                .paragraphStyle: pStyle,
            ]
            let lines = ["No accounts yet.", "Add one below."]
            let lh: CGFloat = 20
            let y0 = (bounds.height - lh * CGFloat(lines.count)) / 2.0
            for (i, line) in lines.enumerated() {
                (line as NSString).draw(
                    in: NSRect(x: 8, y: y0 + CGFloat(i) * lh, width: bounds.width - 16, height: lh),
                    withAttributes: attrs
                )
            }
            return
        }

        clampScroll()

        let nameStyle = NSMutableParagraphStyle()
        nameStyle.lineBreakMode = .byTruncatingTail
        let nameAttrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 12.5, weight: .semibold),
            .foregroundColor: pal.name,
            .paragraphStyle: nameStyle,
        ]
        let codeAttrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 25, weight: .bold),
            .foregroundColor: pal.text,
        ]

        let now = ProcessInfo.processInfo.systemUptime
        if copiedAccount != nil && now >= copiedUntil {
            copiedAccount = nil
            copiedUntil = 0
        }
        let bgRGB = pal.bg.usingColorSpace(.sRGB) ?? pal.bg
        let darkBg = (0.299 * bgRGB.redComponent + 0.587 * bgRGB.greenComponent + 0.114 * bgRGB.blueComponent) < 0.5
        let trashBaseX = bounds.width - Self.iconRightMargin - Self.deleteIconSize

        for (i, acc) in accs.enumerated() {
            let y = CGFloat(i) * Self.rowH - scrollOffset
            if y + Self.rowH <= 0 || y >= bounds.height { continue }

            let isCopied = (copiedAccount != nil && acc === copiedAccount && now < copiedUntil)
            let rawR = reveal[ObjectIdentifier(acc)] ?? 0
            let r = Self.easeOutCubic(rawR)
            let isHoveredRow = (hoveredAccount != nil && acc === hoveredAccount)
            let rowBg = (i == selected) ? pal.sel : (i % 2 == 0 ? pal.bg : pal.rowAlt)
            rowBg.setFill()
            NSRect(x: 0, y: y, width: bounds.width, height: Self.rowH).fill()

            let nameRightPad: CGFloat = 30 + (isCopied ? 26 : 0) + (26 * r).rounded()
            (acc.name as NSString).draw(
                in: NSRect(x: 16, y: y + 8, width: bounds.width - nameRightPad, height: 18),
                withAttributes: nameAttrs
            )

            let codeStr = acc.secret == nil ? "invalid key" : Self.groupCode(acc.code)
            (codeStr as NSString).draw(at: NSPoint(x: 14, y: y + 26), withAttributes: codeAttrs)

            if isCopied {
                let icon = darkBg ? copiedIconLight : copiedIconDark
                let clipX = trashBaseX - (Self.deleteIconSize + Self.iconGap) * r
                let iconRect = NSRect(
                    x: clipX,
                    y: y + (Self.rowH - Self.copiedIconSize) / 2.0,
                    width: Self.copiedIconSize,
                    height: Self.copiedIconSize
                )
                icon.draw(in: iconRect)
            }

            if r > 0.01 {
                let trashX = trashBaseX + (1.0 - r) * 6.0
                let trashY = y + (Self.rowH - Self.deleteIconSize) / 2.0
                if isHoveredRow && hoverOnDelete {
                    let pillRect = NSRect(
                        x: trashX - 4,
                        y: trashY - 4,
                        width: Self.deleteIconSize + 8,
                        height: Self.deleteIconSize + 8
                    )
                    pal.red.withAlphaComponent(0.14 * r).setFill()
                    NSBezierPath(roundedRect: pillRect, xRadius: 4, yRadius: 4).fill()
                }
                let iconCol = (isHoveredRow && hoverOnDelete) ? pal.red : pal.muted
                Self.drawTrashIcon(x: trashX, y: trashY, size: Self.deleteIconSize, color: iconCol, alpha: r)
            }

            if i < accs.count - 1 {
                pal.border.setFill()
                NSRect(x: 0, y: y + Self.rowH - 1, width: bounds.width, height: 1).fill()
            }
        }

        let totalH = CGFloat(accs.count) * Self.rowH
        if totalH > bounds.height && bounds.height > 0 {
            let thumbH = max(18, bounds.height * bounds.height / totalH)
            let maxOff = totalH - bounds.height
            let thumbY = maxOff > 0 ? scrollOffset * (bounds.height - thumbH) / maxOff : 0
            pal.border.setFill()
            NSRect(x: bounds.width - 3, y: thumbY, width: 3, height: thumbH).fill()
        }
    }
}

// MARK: - Countdown Strip with Firework Sparkles

final class CountdownStripView: NSView {
    static let stripH: CGFloat = 30

    private struct Spark {
        var x: CGFloat
        var y: CGFloat
        var vx: CGFloat
        var vy: CGFloat
        var life: Double
        var maxLife: Double
        var size: CGFloat
        var r: CGFloat
        var g: CGFloat
        var b: CGFloat
        var isStar: Bool
    }

    private var sparks: [Spark] = []
    private var lastTick: TimeInterval = ProcessInfo.processInfo.systemUptime
    private var lastSec: Int = -1

    override var isFlipped: Bool { true }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        if #available(macOS 14.0, *) { clipsToBounds = true }
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        if #available(macOS 14.0, *) { clipsToBounds = true }
    }

    func reset() {
        lastTick = ProcessInfo.processInfo.systemUptime
        lastSec = -1
        sparks.removeAll()
        needsDisplay = true
    }

    private func emitBurst(cx: CGFloat, cy: CGFloat, count: Int, accent: NSColor, scale: CGFloat) {
        let accRGB = accent.usingColorSpace(.sRGB) ?? accent
        let colors: [(CGFloat, CGFloat, CGFloat)] = [
            (1.0, 1.0, 1.0),
            (1.0, 232.0 / 255.0, 120.0 / 255.0),
            (1.0, 168.0 / 255.0, 55.0 / 255.0),
            (accRGB.redComponent, accRGB.greenComponent, accRGB.blueComponent),
        ]
        for _ in 0..<count {
            let ang = Double.random(in: 0.05...0.95) * Double.pi
            let spd = CGFloat(Double.random(in: 18.0...62.0)) * scale
            let maxLife = Double.random(in: 0.28...0.70)
            let c = colors[Int.random(in: 0..<colors.count)]
            sparks.append(Spark(
                x: cx + CGFloat.random(in: -1.5...1.5),
                y: cy + CGFloat.random(in: 0...2.5),
                vx: CGFloat(cos(ang)) * spd * 0.75,
                vy: CGFloat(sin(ang)) * spd * 0.55,
                life: maxLife,
                maxLife: maxLife,
                size: CGFloat.random(in: 1.4...3.2),
                r: c.0, g: c.1, b: c.2,
                isStar: Int.random(in: 0..<3) == 0
            ))
        }
        if sparks.count > 56 {
            sparks.removeFirst(sparks.count - 56)
        }
    }

    func tick() {
        let w = bounds.width
        guard w > 0, !isHidden else { return }
        let nowM = ProcessInfo.processInfo.systemUptime
        var dt = nowM - lastTick
        lastTick = nowM
        if dt <= 0 || dt > 0.2 { dt = 0.045 }

        let now = Date().timeIntervalSince1970
        let left = 30.0 - now.truncatingRemainder(dividingBy: 30.0)
        let secs = max(1, min(30, Int(ceil(left))))
        let pal = Palette.current
        let accent = left <= 5.0 ? pal.red : pal.blue
        let tipX = w * CGFloat(left / 30.0)

        var alive: [Spark] = []
        alive.reserveCapacity(sparks.count)
        for var sp in sparks {
            sp.life -= dt
            if sp.life > 0 && sp.y <= Self.stripH + 8 {
                sp.vy += 48.0 * CGFloat(dt)
                sp.x += sp.vx * CGFloat(dt)
                sp.y += sp.vy * CGFloat(dt)
                alive.append(sp)
            }
        }
        sparks = alive

        if Int.random(in: 0..<100) < 70 {
            emitBurst(cx: tipX, cy: 1.5, count: 1, accent: accent, scale: 0.6)
        }
        if secs != lastSec {
            let burst = secs == 30 ? 12 : (secs <= 5 ? 8 : 4)
            emitBurst(cx: tipX, cy: 1.5, count: burst, accent: accent, scale: secs == 30 ? 1.1 : 0.85)
            lastSec = secs
        }
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        let pal = Palette.current
        pal.rowAlt.setFill()
        bounds.fill()

        pal.border.setFill()
        NSRect(x: 0, y: 0, width: bounds.width, height: 1).fill()

        let now = Date().timeIntervalSince1970
        let left = 30.0 - now.truncatingRemainder(dividingBy: 30.0)
        let secs = max(1, min(30, Int(ceil(left))))
        let accent = left <= 5.0 ? pal.red : pal.blue

        let barW = bounds.width * CGFloat(left / 30.0)
        if barW >= 1 {
            accent.setFill()
            NSRect(x: 0, y: 0, width: barW, height: 3).fill()
        }

        let txt = "\(secs)s" as NSString
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 18, weight: .bold),
            .foregroundColor: accent,
        ]
        let sz = txt.size(withAttributes: attrs)
        txt.draw(at: NSPoint(x: (bounds.width - sz.width) / 2.0, y: 6), withAttributes: attrs)

        NSGraphicsContext.saveGraphicsState()
        bounds.clip()
        for sp in sparks {
            let frac = max(0.0, min(1.0, CGFloat(sp.life / sp.maxLife)))
            let col = NSColor(srgbRed: sp.r, green: sp.g, blue: sp.b, alpha: frac)
            if sp.isStar {
                col.setStroke()
                let r = sp.size * (0.7 + 0.6 * frac)
                let p = NSBezierPath()
                p.lineWidth = 1.3
                p.move(to: NSPoint(x: sp.x - r, y: sp.y))
                p.line(to: NSPoint(x: sp.x + r, y: sp.y))
                p.move(to: NSPoint(x: sp.x, y: sp.y - r))
                p.line(to: NSPoint(x: sp.x, y: sp.y + r))
                p.stroke()
            } else {
                col.setFill()
                let rad = sp.size * (0.5 + 0.7 * frac) * 0.5
                NSBezierPath(ovalIn: NSRect(x: sp.x - rad, y: sp.y - rad, width: rad * 2, height: rad * 2)).fill()
            }
        }
        NSGraphicsContext.restoreGraphicsState()
    }
}

// MARK: - Key-Handling Floating Panel

final class TotpPanel: NSPanel {
    var onKeyEvent: ((NSEvent) -> Bool)?

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown, let handler = onKeyEvent, handler(event) {
            return
        }
        super.sendEvent(event)
    }
}

// MARK: - Popup Controller

final class PopupController: NSObject, NSTextFieldDelegate {
    private static let headerH: CGFloat = 37
    private static let emptyH: CGFloat = 70
    private static let footerBaseH: CGFloat = 80
    private static let typeAheadTimeout: TimeInterval = 1.0
    private static let undoDuration: TimeInterval = 10.0
    private static let restoredDuration: TimeInterval = 3.0
    private static let restoredFade: TimeInterval = 0.8
    private static let heightAnimSec: TimeInterval = 0.22
    private static let undoBtnW: CGFloat = 56
    private static let undoBtnH: CGFloat = 24
    private static let undoGap: CGFloat = 6

    let panel: TotpPanel
    private weak var lastAnchorButton: NSStatusBarButton?
    private var typeAhead: String = ""
    private var typeAheadTime: TimeInterval = 0
    private var pendingUndo: (account: Account, index: Int, expiresAt: TimeInterval)?
    private var showingUndoStatus = false
    private var showingRestoredStatus = false
    private var restoredStatusUntil: TimeInterval = 0
    private var heightAnimTimer: Timer?
    private var heightAnimStart: TimeInterval = 0
    private var heightAnimFrom: CGFloat = 0
    private var heightAnimTo: CGFloat = 0
    private let rootView = FlippedView()
    private let headerView = FlippedView()
    private let headerDivider = FlippedView()
    private let footerView = FlippedView()
    private let footerDivider = FlippedView()
    private let listView: CodeListView
    private let countdownView = CountdownStripView()
    private let btnImport: HeaderActionButton
    private let btnExport: HeaderActionButton
    private let btnUpdate: SolidButton
    private let btnUndo: SolidButton
    private let btnQrScan: QrScanIconButton
    private let lblStatus: NSTextField
    private let tbName = NSTextField()
    private let tbKey = NSTextField()
    private let btnAdd: SolidButton

    private let accountsProvider: () -> [Account]
    private let onAccountsChanged: ([Account]) throws -> Void
    private let onImport: () -> Void
    private let onExport: () -> Void
    private let onCameraScan: () -> Void
    private let onUpdate: () -> Void
    private let onCopied: (String) -> Void

    private var timer: Timer?
    private var clickMonitor: Any?
    private(set) var lastHideTime: TimeInterval = 0
    private var hasUpdate = false

    init(
        accountsProvider: @escaping () -> [Account],
        onAccountsChanged: @escaping ([Account]) throws -> Void,
        onImport: @escaping () -> Void,
        onExport: @escaping () -> Void,
        onCameraScan: @escaping () -> Void,
        onUpdate: @escaping () -> Void,
        onCopied: @escaping (String) -> Void = { _ in }
    ) {
        self.accountsProvider = accountsProvider
        self.onAccountsChanged = onAccountsChanged
        self.onImport = onImport
        self.onExport = onExport
        self.onCameraScan = onCameraScan
        self.onUpdate = onUpdate
        self.onCopied = onCopied

        let initW = CodeListView.rowW + 2
        panel = TotpPanel(
            contentRect: NSRect(x: 0, y: 0, width: initW, height: 200),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = .floating
        panel.hasShadow = true
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        panel.isReleasedWhenClosed = false

        var copyClosure: ((Account) -> Void)?
        listView = CodeListView(accountsProvider: accountsProvider) { acc in
            copyClosure?(acc)
        }

        btnImport = HeaderActionButton(kind: .importGlyph, title: "Import", tooltip: "Import accounts (URL or QR code)...", target: nil, action: nil)
        btnExport = HeaderActionButton(kind: .exportGlyph, title: "Export", tooltip: "Export accounts...", target: nil, action: nil)
        btnUpdate = SolidButton(title: "Update", target: nil, action: nil)
        btnUndo = SolidButton(title: "Undo", target: nil, action: nil)
        btnUndo.buttonFont = .systemFont(ofSize: 12, weight: .semibold)
        btnUndo.toolTip = "Restore deleted account"
        btnQrScan = QrScanIconButton(tooltip: "Scan QR code with camera", target: nil, action: nil)
        lblStatus = makeLabel("Add account", font: .systemFont(ofSize: 12), color: Palette.current.muted)
        lblStatus.lineBreakMode = .byTruncatingTail
        btnAdd = SolidButton(title: "Add", target: nil, action: nil)

        super.init()

        copyClosure = { [weak self] acc in
            self?.copyAndClose(acc)
        }
        listView.onDelete = { [weak self] acc in
            self?.deleteAccount(acc)
        }
        listView.onContextMenu = { [weak self] acc, event in
            self?.showRowContextMenu(for: acc, event: event)
        }
        listView.onUserClick = { [weak self] in
            self?.resetTypeAhead()
        }

        btnImport.target = self; btnImport.action = #selector(importClicked)
        btnExport.target = self; btnExport.action = #selector(exportClicked)
        btnUpdate.target = self; btnUpdate.action = #selector(updateClicked)
        btnUpdate.toolTip = "Install available update..."
        btnUpdate.isHidden = true
        btnUndo.target = self; btnUndo.action = #selector(undoClicked)
        btnUndo.isHidden = true
        btnQrScan.target = self; btnQrScan.action = #selector(cameraClicked)
        btnAdd.target = self; btnAdd.action = #selector(addAccount)

        tbName.placeholderString = "Name"
        tbName.font = .systemFont(ofSize: 12.5)
        tbName.delegate = self

        tbKey.placeholderString = "Key"
        tbKey.font = .systemFont(ofSize: 12.5)
        tbKey.delegate = self

        panel.contentView = rootView
        rootView.addSubview(headerView)
        rootView.addSubview(listView)
        rootView.addSubview(footerView)

        headerView.addSubview(headerDivider)
        headerView.addSubview(btnUpdate)
        headerView.addSubview(btnImport)
        headerView.addSubview(btnExport)

        footerView.addSubview(footerDivider)
        footerView.addSubview(countdownView)
        footerView.addSubview(lblStatus)
        footerView.addSubview(btnQrScan)
        footerView.addSubview(btnUndo)
        footerView.addSubview(tbName)
        footerView.addSubview(tbKey)
        footerView.addSubview(btnAdd)

        panel.onKeyEvent = { [weak self] event in
            self?.handleKeyEvent(event) ?? false
        }

        if let saved = Store.loadUndo(), !Store.has(accountsProvider(), name: saved.account.name) {
            pendingUndo = saved
        } else {
            Store.clearUndo()
        }

        applyTheme()
        layoutPopup()
    }

    var isVisible: Bool {
        panel.isVisible
    }

    func applyTheme() {
        let pal = Palette.current
        panel.appearance = NSAppearance(named: Settings.dark ? .darkAqua : .aqua)
        rootView.bgColor = pal.border
        headerView.bgColor = pal.rowAlt
        headerDivider.bgColor = pal.border
        footerView.bgColor = pal.rowAlt
        footerDivider.bgColor = pal.border
        btnUpdate.fillColor = pal.blue
        btnUndo.fillColor = pal.blue
        btnAdd.fillColor = pal.blue
        if showingUndoStatus, pendingUndo != nil {
            lblStatus.textColor = pal.red
        } else if showingRestoredStatus {
            tickRestoredStatus()
        } else {
            lblStatus.textColor = pal.muted
        }
        tbName.textColor = pal.text
        tbName.backgroundColor = pal.inputBg
        tbKey.textColor = pal.text
        tbKey.backgroundColor = pal.inputBg
        btnImport.needsDisplay = true
        btnExport.needsDisplay = true
        btnUndo.needsDisplay = true
        btnQrScan.needsDisplay = true
        listView.needsDisplay = true
        countdownView.needsDisplay = true
        rootView.needsDisplay = true
    }

    func setUpdateAvailable(_ version: [Int]?) {
        if let version = version {
            hasUpdate = true
            btnUpdate.isHidden = false
            btnUpdate.toolTip = "Install update \(Updater.formatVersion(version))..."
        } else {
            hasUpdate = false
            btnUpdate.isHidden = true
        }
        layoutPopup()
    }

    private func naturalContentH() -> CGFloat {
        let accs = accountsProvider()
        let hasAcc = !accs.isEmpty
        let screenH = (NSScreen.main?.visibleFrame.height ?? 800)
        let topOff: CGFloat = hasAcc ? CountdownStripView.stripH : 0
        let footerH = Self.footerBaseH + topOff
        let rawListH = hasAcc ? CGFloat(accs.count) * CodeListView.rowH : Self.emptyH
        let maxListH = max(CodeListView.rowH * 2, screenH - footerH - Self.headerH - 28)
        return min(rawListH, maxListH) + topOff
    }

    private func applyContentHeight(_ contentH: CGFloat, reposition: Bool) {
        let accs = accountsProvider()
        let hasAcc = !accs.isEmpty
        countdownView.isHidden = !hasAcc

        let w = CodeListView.rowW
        let topOff: CGFloat = hasAcc ? CountdownStripView.stripH : 0
        let listH = max(0, contentH - topOff)
        let footerH = Self.footerBaseH + topOff

        let totalW = w + 2
        let totalH = Self.headerH + listH + footerH + 2
        if reposition {
            let size = NSSize(width: totalW, height: totalH)
            if let btn = lastAnchorButton, let btnWin = btn.window {
                let btnFrame = btnWin.convertToScreen(btn.convert(btn.bounds, to: nil))
                let screen = btnWin.screen ?? NSScreen.main ?? NSScreen.screens.first
                var x = btnFrame.maxX - size.width
                var y = btnFrame.minY - size.height - 4
                if let vf = screen?.visibleFrame {
                    x = max(vf.minX + 6, min(x, vf.maxX - size.width - 6))
                    y = max(vf.minY + 6, min(y, vf.maxY - size.height - 6))
                }
                panel.setFrame(NSRect(x: x, y: y, width: totalW, height: totalH), display: true)
            } else {
                panel.setContentSize(size)
            }
        } else {
            panel.setContentSize(NSSize(width: totalW, height: totalH))
        }
        rootView.frame = NSRect(x: 0, y: 0, width: totalW, height: totalH)

        headerView.frame = NSRect(x: 1, y: 1, width: w, height: Self.headerH)
        headerDivider.frame = NSRect(x: 0, y: Self.headerH - 1, width: w, height: 1)

        btnExport.frame = NSRect(x: w - 8 - 74, y: 5, width: 74, height: 26)
        btnImport.frame = NSRect(x: w - 8 - 74 - 6 - 74, y: 5, width: 74, height: 26)
        btnUpdate.frame = NSRect(x: w - 8 - 74 - 6 - 74 - 6 - 68, y: 6, width: 68, height: 24)
        btnUpdate.isHidden = !hasUpdate

        listView.frame = NSRect(x: 1, y: 1 + Self.headerH, width: w, height: listH)

        let fy = 1 + Self.headerH + listH
        footerView.frame = NSRect(x: 1, y: fy, width: w, height: footerH)

        if hasAcc {
            footerDivider.isHidden = true
            countdownView.frame = NSRect(x: 0, y: 0, width: w, height: CountdownStripView.stripH)
        } else {
            footerDivider.isHidden = false
            footerDivider.frame = NSRect(x: 0, y: 0, width: w, height: 1)
        }

        layoutStatusRow()

        let addY = topOff + 38
        tbName.frame = NSRect(x: 10, y: addY, width: 84, height: 26)
        tbKey.frame = NSRect(x: 100, y: addY, width: w - 166, height: 26)
        btnAdd.frame = NSRect(x: w - 58, y: addY, width: 48, height: 26)

        rootView.needsDisplay = true
        headerView.needsDisplay = true
        headerDivider.needsDisplay = true
        listView.needsDisplay = true
        footerView.needsDisplay = true
        footerDivider.needsDisplay = true
        countdownView.needsDisplay = true
    }

    private func layoutPopup() {
        stopHeightAnimation()
        applyContentHeight(naturalContentH(), reposition: false)
    }

    private func stopHeightAnimation() {
        heightAnimTimer?.invalidate()
        heightAnimTimer = nil
    }

    private func startHeightAnimation(from fromContentH: CGFloat) {
        let target = naturalContentH()
        stopHeightAnimation()
        if !panel.isVisible || abs(target - fromContentH) < 1 {
            applyContentHeight(target, reposition: panel.isVisible)
            return
        }
        heightAnimFrom = fromContentH
        heightAnimTo = target
        heightAnimStart = ProcessInfo.processInfo.systemUptime
        heightAnimTimer = Timer.scheduledTimer(withTimeInterval: 0.016, repeats: true) { [weak self] _ in
            self?.tickHeightAnimation()
        }
    }

    private func tickHeightAnimation() {
        guard panel.isVisible else {
            stopHeightAnimation()
            return
        }
        let p = (ProcessInfo.processInfo.systemUptime - heightAnimStart) / Self.heightAnimSec
        if p >= 1.0 {
            stopHeightAnimation()
            applyContentHeight(heightAnimTo, reposition: true)
            return
        }
        let clamped = max(0.0, p)
        let inv = 1.0 - clamped
        let eased = CGFloat(1.0 - inv * inv * inv)
        let cur = heightAnimFrom + (heightAnimTo - heightAnimFrom) * eased
        applyContentHeight(cur, reposition: true)
    }

    private func positionPopup(anchorButton: NSStatusBarButton?) {
        let size = panel.frame.size
        if let btn = anchorButton, let btnWin = btn.window {
            let btnFrame = btnWin.convertToScreen(btn.convert(btn.bounds, to: nil))
            let screen = btnWin.screen ?? NSScreen.main ?? NSScreen.screens.first
            var x = btnFrame.maxX - size.width
            var y = btnFrame.minY - size.height - 4
            if let vf = screen?.visibleFrame {
                x = max(vf.minX + 6, min(x, vf.maxX - size.width - 6))
                y = max(vf.minY + 6, min(y, vf.maxY - size.height - 6))
            }
            panel.setFrameOrigin(NSPoint(x: x, y: y))
            return
        }
        if let screen = NSScreen.main ?? NSScreen.screens.first {
            let vf = screen.visibleFrame
            panel.setFrameOrigin(NSPoint(x: vf.maxX - size.width - 10, y: vf.maxY - size.height - 10))
        }
    }

    private func updateCodes() {
        let counter = Int64(floor(Date().timeIntervalSince1970 / 30.0))
        var changed = false
        for acc in accountsProvider() {
            if acc.counter == counter { continue }
            acc.counter = counter
            acc.code = Totp.code(secret: acc.secret, counter: counter)
            changed = true
        }
        if changed {
            listView.needsDisplay = true
        }
    }

    private func copyAccount(_ acc: Account) -> Bool {
        guard !acc.code.isEmpty else { return false }
        Clipboard.copyText(acc.code)
        return true
    }

    private func copyAndClose(_ acc: Account) {
        guard copyAccount(acc) else { return }
        listView.markCopied(acc)
        let name = acc.name
        hide(restoreFocus: true)
        onCopied(name)
    }

    func show(anchorButton: NSStatusBarButton?) {
        lastAnchorButton = anchorButton
        if !panel.isVisible {
            FocusTracker.capture()
        }
        resetTypeAhead()
        checkUndoExpired()
        clearRestoredStatus()
        showingUndoStatus = false
        lblStatus.stringValue = "Add account"
        lblStatus.textColor = Palette.current.muted
        layoutPopup()
        updateUndoUI()
        updateCodes()
        listView.checkCopyExpired()
        listView.needsDisplay = true
        countdownView.reset()
        positionPopup(anchorButton: anchorButton)

        activateApp()
        panel.makeKeyAndOrderFront(nil)

        let accs = accountsProvider()
        let undoActive: Bool
        if let pending = pendingUndo, Date().timeIntervalSince1970 < pending.expiresAt {
            undoActive = true
        } else {
            undoActive = false
        }
        if undoActive {
            if !accs.isEmpty && (listView.selected < 0 || listView.selected >= accs.count) {
                listView.selectRow(0)
            }
            panel.makeFirstResponder(btnUndo)
        } else if accs.isEmpty {
            panel.makeFirstResponder(tbKey)
        } else {
            if listView.selected < 0 || listView.selected >= accs.count {
                listView.selectRow(0)
            }
            panel.makeFirstResponder(listView)
        }

        if timer == nil {
            timer = Timer.scheduledTimer(withTimeInterval: 0.045, repeats: true) { [weak self] _ in
                self?.onTick()
            }
        }
        installClickMonitor()
    }

    func hide(restoreFocus: Bool = false) {
        resetTypeAhead()
        stopHeightAnimation()
        listView.resetHover()
        timer?.invalidate()
        timer = nil
        removeClickMonitor()
        if panel.isVisible {
            panel.orderOut(nil)
            lastHideTime = ProcessInfo.processInfo.systemUptime
        }
        if restoreFocus {
            FocusTracker.restore()
        } else {
            FocusTracker.clear()
        }
    }

    func toggle(anchorButton: NSStatusBarButton?) {
        if panel.isVisible {
            hide(restoreFocus: true)
        } else {
            show(anchorButton: anchorButton)
        }
    }

    func refreshAfterImport(added: Int, singleName: String? = nil, anchorButton: NSStatusBarButton?) {
        let accs = accountsProvider()
        show(anchorButton: anchorButton)
        if added > 0 && accs.count >= added {
            listView.selectRow(accs.count - added)
        }
        if added == 1, let name = singleName {
            lblStatus.stringValue = "Added \(name)"
        } else {
            lblStatus.stringValue = "Imported \(added) account(s)"
        }
        lblStatus.textColor = Palette.current.green
    }

    func showStatusMessage(_ msg: String, isError: Bool = false, anchorButton: NSStatusBarButton?) {
        show(anchorButton: anchorButton)
        lblStatus.stringValue = msg
        lblStatus.textColor = isError ? Palette.current.red : Palette.current.green
    }

    private func onTick() {
        guard panel.isVisible else {
            timer?.invalidate()
            timer = nil
            return
        }
        updateCodes()
        listView.checkCopyExpired()
        listView.tickAnimation()
        checkUndoExpired()
        tickUndoAnimation()
        tickRestoredStatus()
        if !accountsProvider().isEmpty {
            countdownView.tick()
        }
    }

    private func installClickMonitor() {
        removeClickMonitor()
        clickMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            guard let self = self, self.panel.isVisible, !self.listView.isContextMenuOpen else { return }
            let mouse = NSEvent.mouseLocation
            if !self.panel.frame.contains(mouse) {
                self.hide(restoreFocus: false)
            }
        }
    }

    private func removeClickMonitor() {
        if let m = clickMonitor {
            NSEvent.removeMonitor(m)
            clickMonitor = nil
        }
    }

    private func setStatus(_ msg: String, color: NSColor) {
        lblStatus.alphaValue = 1.0
        lblStatus.stringValue = msg
        lblStatus.textColor = color
    }

    private func clearRestoredStatus() {
        showingRestoredStatus = false
        restoredStatusUntil = 0
        lblStatus.alphaValue = 1.0
    }

    private func tickRestoredStatus() {
        guard showingRestoredStatus else { return }
        let remaining = restoredStatusUntil - ProcessInfo.processInfo.systemUptime
        if remaining <= 0 {
            clearRestoredStatus()
            if !showingUndoStatus {
                setStatus("Add account", color: Palette.current.muted)
            }
            return
        }
        if remaining >= Self.restoredFade {
            lblStatus.alphaValue = 1.0
        } else {
            lblStatus.alphaValue = max(0.0, min(1.0, CGFloat(remaining / Self.restoredFade)))
        }
    }

    private func showRowContextMenu(for acc: Account, event: NSEvent) {
        let menu = NSMenu()
        let delItem = NSMenuItem(title: "Delete", action: #selector(contextDeleteClicked(_:)), keyEquivalent: "")
        delItem.target = self
        delItem.representedObject = acc
        menu.addItem(delItem)
        listView.setContextMenuOpen(true)
        NSMenu.popUpContextMenu(menu, with: event, for: listView)
        listView.setContextMenuOpen(false)
    }

    @objc private func contextDeleteClicked(_ sender: NSMenuItem) {
        guard let acc = sender.representedObject as? Account else { return }
        deleteAccount(acc)
    }

    @objc private func undoClicked() {
        undoDelete()
    }

    private func deleteAccount(_ acc: Account) {
        var accs = accountsProvider()
        guard let idx = accs.firstIndex(where: { $0 === acc }) else { return }
        let prevContentH = listView.frame.height + (accs.isEmpty ? 0 : CountdownStripView.stripH)
        accs.remove(at: idx)
        do {
            try onAccountsChanged(accs)
        } catch {
            setStatus("Could not save", color: Palette.current.red)
            return
        }
        resetTypeAhead()
        clearRestoredStatus()
        listView.clearCopiedIfSame(acc)
        listView.removeRevealState(acc)
        let expiresAt = Date().timeIntervalSince1970 + Self.undoDuration
        pendingUndo = (account: acc, index: idx, expiresAt: expiresAt)
        Store.saveUndo(account: acc, index: idx, expiresAt: expiresAt)
        showingUndoStatus = true

        if accs.isEmpty {
            listView.selectRow(-1)
        } else {
            let targetListH = max(0, naturalContentH() - CountdownStripView.stripH)
            listView.selectRow(min(idx, accs.count - 1), viewportHeight: targetListH)
        }
        updateUndoUI()
        startHeightAnimation(from: prevContentH)
        listView.needsDisplay = true
        panel.makeFirstResponder(btnUndo)
    }

    private func undoDelete() {
        guard let pending = pendingUndo else { return }
        var accs = accountsProvider()
        let pal = Palette.current
        if Store.has(accs, name: pending.account.name) {
            clearUndoState(resetStatus: false)
            setStatus("'\(pending.account.name)' already exists", color: pal.red)
            return
        }
        let prevContentH = listView.frame.height + (accs.isEmpty ? 0 : CountdownStripView.stripH)
        let insertAt = max(0, min(pending.index, accs.count))
        accs.insert(pending.account, at: insertAt)
        do {
            try onAccountsChanged(accs)
        } catch {
            setStatus("Could not save", color: pal.red)
            return
        }
        resetTypeAhead()
        clearUndoState(resetStatus: false)
        updateCodes()
        if accs.count == 1 {
            countdownView.reset()
        }
        let targetListH = max(0, naturalContentH() - (accs.isEmpty ? 0 : CountdownStripView.stripH))
        listView.selectRow(insertAt, viewportHeight: targetListH)
        panel.makeFirstResponder(listView)
        showingRestoredStatus = true
        restoredStatusUntil = ProcessInfo.processInfo.systemUptime + Self.restoredDuration
        setStatus("Restored \(pending.account.name)", color: pal.green)
        startHeightAnimation(from: prevContentH)
    }

    private func layoutStatusRow() {
        let w = CodeListView.rowW
        let y: CGFloat = accountsProvider().isEmpty ? 0 : CountdownStripView.stripH
        if let pending = pendingUndo, Date().timeIntervalSince1970 < pending.expiresAt {
            btnQrScan.isHidden = true
            btnUndo.isHidden = false
            lblStatus.frame = NSRect(x: 10, y: y + 10, width: w - 10 - Self.undoBtnW - Self.undoGap - 10, height: 18)
            btnUndo.frame = NSRect(x: w - 10 - Self.undoBtnW, y: y + 7, width: Self.undoBtnW, height: Self.undoBtnH)
            applyUndoFade()
        } else {
            btnUndo.isHidden = true
            btnUndo.alphaValue = 1.0
            btnQrScan.isHidden = false
            lblStatus.frame = NSRect(x: 10, y: y + 10, width: w - 50, height: 18)
            btnQrScan.frame = NSRect(x: w - 36, y: y + 6, width: 26, height: 26)
        }
    }

    private func applyUndoFade() {
        guard let pending = pendingUndo else { return }
        let remaining = max(0.0, pending.expiresAt - Date().timeIntervalSince1970)
        let progress = max(0.0, min(1.0, 1.0 - remaining / Self.undoDuration))
        btnUndo.alphaValue = CGFloat(1.0 - 0.5 * progress)
    }

    private func tickUndoAnimation() {
        if let pending = pendingUndo, Date().timeIntervalSince1970 < pending.expiresAt {
            applyUndoFade()
        }
    }

    private func clearUndoState(resetStatus: Bool) {
        pendingUndo = nil
        Store.clearUndo()
        if resetStatus || showingUndoStatus {
            showingUndoStatus = false
            if resetStatus {
                setStatus("Add account", color: Palette.current.muted)
            }
        }
        layoutStatusRow()
    }

    private func updateUndoUI() {
        if let pending = pendingUndo, Date().timeIntervalSince1970 < pending.expiresAt {
            showingUndoStatus = true
            setStatus("Deleted \(pending.account.name)", color: Palette.current.red)
            layoutStatusRow()
        } else {
            clearUndoState(resetStatus: showingUndoStatus)
        }
    }

    private func checkUndoExpired() {
        if let pending = pendingUndo, Date().timeIntervalSince1970 >= pending.expiresAt {
            clearUndoState(resetStatus: showingUndoStatus)
        }
    }

    @objc private func addAccount() {
        let name = tbName.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let key = Totp.normalize(tbKey.stringValue)
        let pal = Palette.current
        if name.range(of: #"^[A-Za-z0-9 ._-]+$"#, options: .regularExpression) == nil {
            setStatus("Name: letters, digits, spaces, . _ - only", color: pal.red)
            return
        }
        if !Totp.isValid(key) {
            setStatus("Key must be base32 (A-Z, 2-7)", color: pal.red)
            return
        }
        var accs = accountsProvider()
        if Store.has(accs, name: name) {
            setStatus("'\(name)' already exists", color: pal.red)
            return
        }
        let prevContentH = listView.frame.height + (accs.isEmpty ? 0 : CountdownStripView.stripH)
        let newAcc = Store.make(name: name, key: key)
        accs.append(newAcc)
        do {
            try onAccountsChanged(accs)
        } catch {
            setStatus("Could not save", color: pal.red)
            return
        }
        clearUndoState(resetStatus: false)
        clearRestoredStatus()
        tbName.stringValue = ""
        tbKey.stringValue = ""
        updateCodes()
        if accs.count == 1 {
            countdownView.reset()
        }
        let targetListH = max(0, naturalContentH() - (accs.isEmpty ? 0 : CountdownStripView.stripH))
        listView.selectRow(accs.count - 1, viewportHeight: targetListH)
        panel.makeFirstResponder(listView)
        setStatus("Added \(name)", color: pal.green)
        startHeightAnimation(from: prevContentH)
    }

    @objc private func importClicked() {
        hide(restoreFocus: false)
        onImport()
    }

    @objc private func exportClicked() {
        hide(restoreFocus: false)
        onExport()
    }

    @objc private func updateClicked() {
        hide(restoreFocus: false)
        onUpdate()
    }

    @objc private func cameraClicked() {
        hide(restoreFocus: false)
        onCameraScan()
    }

    private func resetTypeAhead() {
        typeAhead = ""
        typeAheadTime = 0
    }

    private func findFirstPrefixMatch(_ prefix: String, in accs: [Account]) -> Int? {
        for (i, acc) in accs.enumerated() {
            if acc.name.lowercased().hasPrefix(prefix) {
                return i
            }
        }
        return nil
    }

    private func handleTypeAheadChar(_ ch: Character, accs: [Account]) -> Bool {
        let n = accs.count
        guard n > 0 else { return false }
        let now = ProcessInfo.processInfo.systemUptime
        if !typeAhead.isEmpty && (now - typeAheadTime) > Self.typeAheadTimeout {
            typeAhead = ""
        }
        let lowered = String(ch).lowercased()
        if lowered == " " && typeAhead.isEmpty { return false }
        typeAheadTime = now
        let next = typeAhead + lowered
        if let match = findFirstPrefixMatch(next, in: accs) {
            typeAhead = next
            listView.selectRow(match)
            return true
        }
        if next.count >= 2 && lowered.count == 1, let singleChar = lowered.first,
           next.allSatisfy({ $0 == singleChar }) {
            let start = (listView.selected >= 0 ? listView.selected + 1 : 0) % n
            for off in 0..<n {
                let idx = (start + off) % n
                if accs[idx].name.lowercased().hasPrefix(lowered) {
                    typeAhead = lowered
                    listView.selectRow(idx)
                    return true
                }
            }
        }
        typeAhead = next
        return true
    }

    private func handleTypeAheadBackspace(accs: [Account]) -> Bool {
        guard !typeAhead.isEmpty else { return false }
        let now = ProcessInfo.processInfo.systemUptime
        if (now - typeAheadTime) > Self.typeAheadTimeout {
            resetTypeAhead()
            return false
        }
        typeAhead.removeLast()
        typeAheadTime = now
        if !typeAhead.isEmpty, let match = findFirstPrefixMatch(typeAhead, in: accs) {
            listView.selectRow(match)
        }
        return true
    }

    private func collectFocusableViews(in container: NSView) -> [NSView] {
        var result: [NSView] = []
        let children = container.subviews.sorted { a, b in
            if abs(a.frame.minY - b.frame.minY) > 6 {
                return a.frame.minY < b.frame.minY
            }
            return a.frame.minX < b.frame.minX
        }
        for v in children {
            if v.isHidden || v.alphaValue <= 0.01 { continue }
            if let tf = v as? NSTextField {
                if tf.isEditable && tf.isEnabled {
                    result.append(tf)
                }
                continue
            }
            if let ctrl = v as? NSControl {
                if ctrl.isEnabled && ctrl.acceptsFirstResponder {
                    result.append(ctrl)
                }
                continue
            }
            if v.acceptsFirstResponder {
                result.append(v)
            } else if !v.subviews.isEmpty {
                result.append(contentsOf: collectFocusableViews(in: v))
            }
        }
        return result
    }

    private func advanceFocus(backward: Bool) -> Bool {
        let items = collectFocusableViews(in: rootView)
        guard !items.isEmpty else { return false }
        let fr = panel.firstResponder
        var currentIdx: Int?
        for (i, v) in items.enumerated() {
            if fr === v {
                currentIdx = i
                break
            }
            if let tf = v as? NSTextField, fr === tf.currentEditor() {
                currentIdx = i
                break
            }
        }
        let nextIdx: Int
        if let idx = currentIdx {
            nextIdx = backward
                ? (idx == 0 ? items.count - 1 : idx - 1)
                : (idx + 1) % items.count
        } else {
            nextIdx = backward ? items.count - 1 : 0
        }
        resetTypeAhead()
        panel.makeFirstResponder(items[nextIdx])
        return true
    }

    private func handleKeyEvent(_ event: NSEvent) -> Bool {
        let fr = panel.firstResponder
        let inList = (fr === listView)
        let inName = (fr === tbName || fr === tbName.currentEditor())
        let inKey = (fr === tbKey || fr === tbKey.currentEditor())
        let inInput = inName || inKey
        let accs = accountsProvider()
        let n = accs.count

        // Standard Cmd shortcuts inside text fields (for menu-bar LSUIElement app)
        if inInput && event.modifierFlags.contains(.command),
           let chars = event.charactersIgnoringModifiers?.lowercased() {
            switch chars {
            case "v": NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: self); return true
            case "c": NSApp.sendAction(#selector(NSText.copy(_:)), to: nil, from: self); return true
            case "x": NSApp.sendAction(#selector(NSText.cut(_:)), to: nil, from: self); return true
            case "a": NSApp.sendAction(#selector(NSText.selectAll(_:)), to: nil, from: self); return true
            case "z": NSApp.sendAction(Selector(("undo:")), to: nil, from: self); return true
            default: break
            }
        }

        switch event.keyCode {
        case 53: // Escape
            resetTypeAhead()
            hide(restoreFocus: true)
            return true
        case 48: // Tab / Shift+Tab across all visible focusable views (including future controls)
            let backward = event.modifierFlags.contains(.shift)
            return advanceFocus(backward: backward)
        case 51: // Delete / Backspace
            if inList && handleTypeAheadBackspace(accs: accs) {
                return true
            }
        case 117: // Forward Delete
            let mods = event.modifierFlags.intersection([.command, .option, .control])
            if inList && n > 0 && mods.isEmpty && listView.selected >= 0 && listView.selected < n {
                resetTypeAhead()
                deleteAccount(accs[listView.selected])
                return true
            }
        case 125: // Down
            if inList && n > 0 {
                resetTypeAhead()
                listView.selectRow((listView.selected + 1) % n)
                return true
            }
        case 126: // Up
            if inInput {
                resetTypeAhead()
                panel.makeFirstResponder(listView)
                return true
            } else if inList && n > 0 {
                resetTypeAhead()
                listView.selectRow(listView.selected <= 0 ? n - 1 : listView.selected - 1)
                return true
            }
        case 115: // Home
            if inList && n > 0 {
                resetTypeAhead()
                listView.selectRow(0)
                return true
            }
        case 119: // End
            if inList && n > 0 {
                resetTypeAhead()
                listView.selectRow(n - 1)
                return true
            }
        case 36, 76: // Return / Enter
            if inName {
                panel.makeFirstResponder(tbKey)
                return true
            }
            if inKey {
                addAccount()
                return true
            }
            if inList {
                resetTypeAhead()
                if listView.selected >= 0 && listView.selected < n {
                    copyAndClose(accs[listView.selected])
                    return true
                }
            }
        default:
            if inList && n > 0 {
                let disallowed: NSEvent.ModifierFlags = [.control, .option, .command]
                if event.modifierFlags.intersection(disallowed).isEmpty,
                   let chars = event.characters, chars.count == 1,
                   let ch = chars.first, let scalar = ch.unicodeScalars.first,
                   scalar.value >= 0x20, scalar.value != 0x7F,
                   !(0xF700...0xF8FF).contains(scalar.value) {
                    return handleTypeAheadChar(ch, accs: accs)
                }
            }
        }
        return false
    }
}
