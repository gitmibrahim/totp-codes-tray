// Art.swift - Pixel-art "2FA" icon generator matching TotpTray.cs and linux/art.py
//
// Zero external image assets required. Renders:
// - Monochrome template menu bar icon (auto-adapts to macOS light/dark menu bar)
// - Rounded dark badge app icon at any resolution (plus .iconset PNG export for iconutil)

import AppKit
import CoreGraphics
import Foundation

enum Art {
    private static let glyphs3: [[String]] = [
        ["###", "..#", "###", "#..", "###"], // 2
        ["###", "#..", "###", "#..", "#.."], // F
        ["###", "#.#", "###", "#.#", "#.#"], // A
    ]

    private static let glyphs4: [[String]] = [
        ["####", "...#", "####", "#...", "####"], // 2
        ["####", "#...", "####", "#...", "#..."], // F
        ["####", "#..#", "####", "#..#", "#..#"], // A
    ]

    private static func blendPixel(
        _ buf: inout [UInt8],
        size: Int,
        x: Int,
        y: Int,
        r: UInt8,
        g: UInt8,
        b: UInt8,
        a: UInt8
    ) {
        guard x >= 0, y >= 0, x < size, y < size, a > 0 else { return }
        let idx = (y * size + x) * 4
        if a == 255 || buf[idx + 3] == 0 {
            buf[idx] = r
            buf[idx + 1] = g
            buf[idx + 2] = b
            buf[idx + 3] = a
            return
        }
        let sa = Double(a) / 255.0
        let da = Double(buf[idx + 3]) / 255.0
        let oa = sa + da * (1.0 - sa)
        guard oa > 0 else { return }
        buf[idx] = UInt8(min(255.0, (Double(r) * sa + Double(buf[idx]) * da * (1.0 - sa)) / oa))
        buf[idx + 1] = UInt8(min(255.0, (Double(g) * sa + Double(buf[idx + 1]) * da * (1.0 - sa)) / oa))
        buf[idx + 2] = UInt8(min(255.0, (Double(b) * sa + Double(buf[idx + 2]) * da * (1.0 - sa)) / oa))
        buf[idx + 3] = UInt8(min(255.0, (oa * 255.0).rounded()))
    }

    private static func fillRect(
        _ buf: inout [UInt8],
        size: Int,
        x: Int,
        y: Int,
        w: Int,
        h: Int,
        color: (UInt8, UInt8, UInt8, UInt8)
    ) {
        let x0 = max(0, x)
        let y0 = max(0, y)
        let x1 = min(size, x + w)
        let y1 = min(size, y + h)
        guard x0 < x1, y0 < y1 else { return }
        for py in y0..<y1 {
            for px in x0..<x1 {
                blendPixel(&buf, size: size, x: px, y: py, r: color.0, g: color.1, b: color.2, a: color.3)
            }
        }
    }

    private static func drawLabel(
        _ buf: inout [UInt8],
        imgSize: Int,
        ax: Int,
        ay: Int,
        aw: Int,
        ah: Int,
        color: (UInt8, UInt8, UInt8, UInt8)
    ) {
        let rows = 5
        let glyphs: [[String]]
        let gw: Int
        let cols: Int
        let cw: Int
        let totalH: Int

        if aw >= 22 {
            glyphs = glyphs3
            gw = 3
            cols = 11
            cw = max(1, aw / cols)
            totalH = min(ah - (ah >= 20 ? 2 : 0), max(rows, Int((Double(cw * rows) * 1.65).rounded())))
        } else if aw >= 14 {
            glyphs = glyphs4
            gw = 4
            cols = 14
            cw = 1
            totalH = min(ah - 2, max(10, Int((Double(ah) * 0.74).rounded())))
        } else {
            glyphs = glyphs3
            gw = 3
            cols = 11
            cw = 1
            totalH = min(ah, max(5, Int((Double(ah) * 0.75).rounded())))
        }

        let baseH = totalH / rows
        let rem = totalH % rows
        let order = [1, 3, 0, 4, 2]
        var rh = [Int](repeating: baseH, count: rows)
        for k in 0..<rem {
            rh[order[k]] += 1
        }
        let usedH = rh.reduce(0, +)
        let x0 = ax + (aw - cols * cw) / 2
        let y0 = ay + (ah - usedH) / 2

        for (gi, glyph) in glyphs.enumerated() {
            var cy = y0
            for r in 0..<rows {
                let h = rh[r]
                let chars = Array(glyph[r])
                for c in 0..<gw {
                    if chars[c] == "#" {
                        fillRect(&buf, size: imgSize, x: x0 + (gi * (gw + 1) + c) * cw, y: cy, w: cw, h: h, color: color)
                    }
                }
                cy += h
            }
        }
    }

    private static func roundedRectAlpha(x: Int, y: Int, size: Int, radius: Double) -> Double {
        let samples = [0.25, 0.75]
        let lo = radius
        let hi = Double(size - 1) - radius
        let r2 = radius * radius
        var hits = 0
        for sy in samples {
            let py = Double(y) + sy - 0.5
            for sx in samples {
                let px = Double(x) + sx - 0.5
                guard px >= 0, py >= 0, px <= Double(size - 1), py <= Double(size - 1) else { continue }
                let cx = min(max(px, lo), hi)
                let cy = min(max(py, lo), hi)
                let dx = px - cx
                let dy = py - cy
                if dx * dx + dy * dy <= r2 {
                    hits += 1
                }
            }
        }
        return Double(hits) / 4.0
    }

    static func renderTrayRGBA(size: Int = 36, lightPanel: Bool = true) -> [UInt8] {
        var buf = [UInt8](repeating: 0, count: size * size * 4)
        let c: (UInt8, UInt8, UInt8, UInt8) = lightPanel ? (0, 0, 0, 255) : (255, 255, 255, 255)
        drawLabel(&buf, imgSize: size, ax: 0, ay: 0, aw: size, ah: size, color: c)
        return buf
    }

    static func renderBadgeRGBA(size: Int = 128) -> [UInt8] {
        var buf = [UInt8](repeating: 0, count: size * size * 4)
        let radius = Double(max(2, size / 5))
        for y in 0..<size {
            for x in 0..<size {
                let cov = roundedRectAlpha(x: x, y: y, size: size, radius: radius)
                if cov > 0 {
                    let a = UInt8(min(255.0, (cov * 255.0).rounded()))
                    blendPixel(&buf, size: size, x: x, y: y, r: 22, g: 26, b: 40, a: a)
                }
            }
        }
        let pad = max(1, size / 8)
        drawLabel(&buf, imgSize: size, ax: pad, ay: pad, aw: size - 2 * pad, ah: size - 2 * pad, color: (255, 255, 255, 255))
        return buf
    }

    static func makeCGImage(rgba: [UInt8], width: Int, height: Int) -> CGImage? {
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGBitmapInfo(rawValue: CGImageAlphaInfo.last.rawValue)
        guard let provider = CGDataProvider(data: Data(rgba) as CFData) else { return nil }
        return CGImage(
            width: width,
            height: height,
            bitsPerComponent: 8,
            bitsPerPixel: 32,
            bytesPerRow: width * 4,
            space: colorSpace,
            bitmapInfo: bitmapInfo,
            provider: provider,
            decode: nil,
            shouldInterpolate: false,
            intent: .defaultIntent
        )
    }

    private static func drawClipboard(
        _ buf: inout [UInt8],
        imgSize: Int,
        ax: Int,
        ay: Int,
        aw: Int,
        ah: Int,
        color: (UInt8, UInt8, UInt8, UInt8)
    ) {
        let s = min(aw, ah)
        guard s >= 8 else { return }
        let ox = ax + (aw - s) / 2
        let oy = ay + (ah - s) / 2

        let stroke = max(1, Int((Double(s) / 13.5).rounded()))
        var bw = max(8, Int((Double(s) * 0.75).rounded()))
        if (s - bw) % 2 == 1 { bw -= 1 }
        let bx = ox + (s - bw) / 2
        let by = oy + max(stroke + 1, Int((Double(s) * 0.17).rounded()))
        let bh = s - (by - oy) - (s <= 18 ? 0 : max(0, Int((Double(s) * 0.03).rounded())))

        var clipW = max(4, Int((Double(bw) * 0.50).rounded()))
        if (bw - clipW) % 2 == 1 { clipW += 1 }
        let clipX = bx + (bw - clipW) / 2
        let clipH = max(3, Int((Double(s) * 0.18).rounded()))
        let clipY = oy + max(1, (by - oy) - max(1, Int((Double(s) * 0.09).rounded())))

        var nubW = max(2, Int((Double(clipW) * 0.55).rounded()))
        if (clipW - nubW) % 2 == 1 { nubW += 1 }
        let nubX = clipX + (clipW - nubW) / 2
        let nubH = max(1, clipY - oy)

        // Board outline
        fillRect(&buf, size: imgSize, x: bx, y: by, w: bw, h: stroke, color: color)
        fillRect(&buf, size: imgSize, x: bx, y: by + bh - stroke, w: bw, h: stroke, color: color)
        fillRect(&buf, size: imgSize, x: bx, y: by, w: stroke, h: bh, color: color)
        fillRect(&buf, size: imgSize, x: bx + bw - stroke, y: by, w: stroke, h: bh, color: color)

        // Clear small side notches on top edge so the clip separates cleanly
        let gap = stroke >= 2 ? max(1, stroke / 2) : 1
        let yStart = max(0, by)
        let yEnd = min(imgSize, by + stroke)
        if yStart < yEnd {
            let lStart = max(bx + stroke, clipX - gap)
            let lEnd = min(imgSize, clipX)
            let rStart = max(0, clipX + clipW)
            let rEnd = min(bx + bw - stroke, clipX + clipW + gap)
            for py in yStart..<yEnd {
                if lStart < lEnd {
                    for px in lStart..<lEnd {
                        let idx = (py * imgSize + px) * 4
                        buf[idx] = 0; buf[idx + 1] = 0; buf[idx + 2] = 0; buf[idx + 3] = 0
                    }
                }
                if rStart < rEnd {
                    for px in rStart..<rEnd {
                        let idx = (py * imgSize + px) * 4
                        buf[idx] = 0; buf[idx + 1] = 0; buf[idx + 2] = 0; buf[idx + 3] = 0
                    }
                }
            }
        }

        // Solid top clip + raised nub
        fillRect(&buf, size: imgSize, x: nubX, y: oy, w: nubW, h: nubH, color: color)
        fillRect(&buf, size: imgSize, x: clipX, y: clipY, w: clipW, h: clipH, color: color)

        // Text lines centered vertically inside the board
        let padX = stroke + max(1, Int((Double(s) * 0.08).rounded()))
        let lx = bx + padX
        let lw = (bx + bw - padX) - lx
        let itop = max(by + stroke, clipY + clipH) + max(1, Int((Double(s) * 0.08).rounded()))
        let ibot = by + bh - stroke - max(1, Int((Double(s) * 0.08).rounded()))
        let ih = ibot - itop
        let lh = stroke
        guard lw >= 2, ih >= lh else { return }

        let lines: [(Int, Int)]
        if ih >= 3 * lh + 2 {
            let lineGap = max(1, (ih - 3 * lh) / 2)
            let blockH = 3 * lh + 2 * lineGap
            let y0 = itop + (ih - blockH) / 2
            lines = [
                (y0, lw),
                (y0 + lh + lineGap, lw),
                (y0 + 2 * (lh + lineGap), max(2, Int((Double(lw) * 0.65).rounded()))),
            ]
        } else if ih >= 2 * lh + 1 {
            let lineGap = max(1, ih - 2 * lh)
            let y0 = itop + (ih - (2 * lh + lineGap)) / 2
            lines = [
                (y0, lw),
                (y0 + lh + lineGap, max(2, Int((Double(lw) * 0.70).rounded()))),
            ]
        } else {
            lines = [(itop + (ih - lh) / 2, lw)]
        }
        for (ly, w) in lines {
            fillRect(&buf, size: imgSize, x: lx, y: ly, w: w, h: lh, color: color)
        }
    }

    private static func distToSegment(px: Double, py: Double, x0: Double, y0: Double, x1: Double, y1: Double) -> Double {
        let dx = x1 - x0
        let dy = y1 - y0
        let len2 = dx * dx + dy * dy
        if len2 <= 1e-6 { return hypot(px - x0, py - y0) }
        let t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / len2))
        return hypot(px - (x0 + t * dx), py - (y0 + t * dy))
    }

    private static func drawClipboardCheck(
        _ buf: inout [UInt8],
        imgSize: Int,
        ax: Int,
        ay: Int,
        aw: Int,
        ah: Int,
        color: (UInt8, UInt8, UInt8, UInt8)
    ) {
        let s = min(aw, ah)
        guard s >= 8 else { return }
        let ox = ax + (aw - s) / 2
        let oy = ay + (ah - s) / 2

        let stroke = max(1, Int((Double(s) / 13.5).rounded()))
        var bw = max(8, Int((Double(s) * 0.75).rounded()))
        if (s - bw) % 2 == 1 { bw -= 1 }
        let bx = ox + (s - bw) / 2
        let by = oy + max(stroke + 1, Int((Double(s) * 0.17).rounded()))
        let bh = s - (by - oy) - (s <= 18 ? 0 : max(0, Int((Double(s) * 0.03).rounded())))

        var clipW = max(4, Int((Double(bw) * 0.50).rounded()))
        if (bw - clipW) % 2 == 1 { clipW += 1 }
        let clipX = bx + (bw - clipW) / 2
        let clipH = max(3, Int((Double(s) * 0.18).rounded()))
        let clipY = oy + max(1, (by - oy) - max(1, Int((Double(s) * 0.09).rounded())))

        var nubW = max(2, Int((Double(clipW) * 0.55).rounded()))
        if (clipW - nubW) % 2 == 1 { nubW += 1 }
        let nubX = clipX + (clipW - nubW) / 2
        let nubH = max(1, clipY - oy)

        // Board outline
        fillRect(&buf, size: imgSize, x: bx, y: by, w: bw, h: stroke, color: color)
        fillRect(&buf, size: imgSize, x: bx, y: by + bh - stroke, w: bw, h: stroke, color: color)
        fillRect(&buf, size: imgSize, x: bx, y: by, w: stroke, h: bh, color: color)
        fillRect(&buf, size: imgSize, x: bx + bw - stroke, y: by, w: stroke, h: bh, color: color)

        // Clear small side notches on top edge so the clip separates cleanly
        let gap = stroke >= 2 ? max(1, stroke / 2) : 1
        let yStart = max(0, by)
        let yEnd = min(imgSize, by + stroke)
        if yStart < yEnd {
            let lStart = max(bx + stroke, clipX - gap)
            let lEnd = min(imgSize, clipX)
            let rStart = max(0, clipX + clipW)
            let rEnd = min(bx + bw - stroke, clipX + clipW + gap)
            for py in yStart..<yEnd {
                if lStart < lEnd {
                    for px in lStart..<lEnd {
                        let idx = (py * imgSize + px) * 4
                        buf[idx] = 0; buf[idx + 1] = 0; buf[idx + 2] = 0; buf[idx + 3] = 0
                    }
                }
                if rStart < rEnd {
                    for px in rStart..<rEnd {
                        let idx = (py * imgSize + px) * 4
                        buf[idx] = 0; buf[idx + 1] = 0; buf[idx + 2] = 0; buf[idx + 3] = 0
                    }
                }
            }
        }

        // Solid top clip + raised nub
        fillRect(&buf, size: imgSize, x: nubX, y: oy, w: nubW, h: nubH, color: color)
        fillRect(&buf, size: imgSize, x: clipX, y: clipY, w: clipW, h: clipH, color: color)

        // Centered checkmark inside the board cavity (union SDF so corner doesn't double-blend)
        let itop = max(by + stroke, clipY + clipH)
        let ibot = by + bh - stroke
        let ileft = bx + stroke
        let iright = bx + bw - stroke
        let iw = Double(iright - ileft)
        let ih = Double(ibot - itop)
        guard iw >= 4, ih >= 4 else { return }

        let x1 = Double(ileft) + iw * 0.16
        let y1 = Double(itop) + ih * 0.52
        let x2 = Double(ileft) + iw * 0.42
        let y2 = Double(itop) + ih * 0.76
        let x3 = Double(ileft) + iw * 0.85
        let y3 = Double(itop) + ih * 0.22
        let rad = max(0.75, Double(s) * 0.048)

        let y0i = max(itop, Int(floor(min(y1, min(y2, y3)) - rad - 1.5)))
        let y1i = min(ibot, Int(ceil(max(y1, max(y2, y3)) + rad + 1.5)))
        let x0i = max(ileft, Int(floor(min(x1, min(x2, x3)) - rad - 1.5)))
        let x1i = min(iright, Int(ceil(max(x1, max(x2, x3)) + rad + 1.5)))
        guard x0i < x1i, y0i < y1i else { return }

        for y in y0i..<y1i {
            let py = Double(y) + 0.5
            for x in x0i..<x1i {
                let px = Double(x) + 0.5
                let d = min(
                    distToSegment(px: px, py: py, x0: x1, y0: y1, x1: x2, y1: y2),
                    distToSegment(px: px, py: py, x0: x2, y0: y2, x1: x3, y1: y3)
                )
                let cov = max(0.0, min(1.0, rad + 0.5 - d))
                if cov > 0.01 {
                    let a = UInt8(min(255.0, (Double(color.3) * cov).rounded()))
                    blendPixel(&buf, size: imgSize, x: x, y: y, r: color.0, g: color.1, b: color.2, a: a)
                }
            }
        }
    }

    /// Crisp monochrome clipboard-with-checkmark NSImage for marking the most recently
    /// copied row inside the popup (white on dark backgrounds, near-black on light backgrounds).
    static func clipboardImage(size: Int = 20, darkBackground: Bool) -> NSImage {
        let color: (UInt8, UInt8, UInt8, UInt8) = darkBackground ? (255, 255, 255, 255) : (24, 24, 24, 255)
        let img = NSImage(size: NSSize(width: size, height: size))

        for scale in [1, 2] {
            let px = size * scale
            var buf = [UInt8](repeating: 0, count: px * px * 4)
            drawClipboardCheck(&buf, imgSize: px, ax: 0, ay: 0, aw: px, ah: px, color: color)
            if let rep = NSBitmapImageRep(
                bitmapDataPlanes: nil,
                pixelsWide: px,
                pixelsHigh: px,
                bitsPerSample: 8,
                samplesPerPixel: 4,
                hasAlpha: true,
                isPlanar: false,
                colorSpaceName: .deviceRGB,
                bytesPerRow: px * 4,
                bitsPerPixel: 32
            ), let dst = rep.bitmapData {
                buf.withUnsafeBytes { src in
                    if let base = src.baseAddress {
                        memcpy(dst, base, px * px * 4)
                    }
                }
                rep.size = NSSize(width: size, height: size)
                img.addRepresentation(rep)
            }
        }
        img.isTemplate = false
        return img
    }

    /// Creates a crisp Retina-ready colored NSImage for the copy-feedback animation:
    /// the entire clipboard glows and pulses blue (with subtle tinted body and soft outer
    /// aura) while cross-fading back to the monochrome "2FA" glyph. Non-template so macOS
    /// preserves the blue hue.
    static func menuBarCopyFrameImage(lightPanel: Bool, t: Double, clipAlpha: Double) -> NSImage {
        let ca = max(0.0, min(1.0, clipAlpha))
        let la = 1.0 - ca
        let fg: (Double, Double, Double) = lightPanel ? (24.0, 24.0, 24.0) : (255.0, 255.0, 255.0)

        // 4 punchy pulses over 3.0s (0.75s each)
        let cycles = 4.0
        let wave = 0.5 + 0.5 * cos(2.0 * .pi * cycles * t)
        let beat = pow(wave, 0.8)

        let lo: (Double, Double, Double) = lightPanel ? (15.0, 70.0, 195.0) : (35.0, 100.0, 235.0)
        let hi: (Double, Double, Double) = lightPanel ? (55.0, 150.0, 255.0) : (150.0, 215.0, 255.0)
        let fillCol: (Double, Double, Double) = lightPanel ? (40.0, 130.0, 245.0) : (60.0, 135.0, 255.0)
        let glowCol: (Double, Double, Double) = lightPanel ? (45.0, 135.0, 250.0) : (80.0, 155.0, 255.0)

        let cr = lo.0 + (hi.0 - lo.0) * beat
        let cg = lo.1 + (hi.1 - lo.1) * beat
        let cb = lo.2 + (hi.2 - lo.2) * beat

        let clipStrength = ca * (0.76 + 0.24 * beat)
        let fillAlpha = ca * (0.14 + 0.30 * beat)
        let glowStrength = ca * beat * (lightPanel ? 0.28 : 0.42)

        let rep1x = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: 22,
            pixelsHigh: 18,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 22 * 4,
            bitsPerPixel: 32
        )!
        let rep2x = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: 44,
            pixelsHigh: 36,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 44 * 4,
            bitsPerPixel: 32
        )!

        func fillRectRep(_ rep: NSBitmapImageRep, w: Int, h: Int) {
            let sq = max(w, h)
            let padY = max(1, (sq - h) / 2)
            let s = min(w, h)
            let ox = (w - s) / 2
            let oy = padY + (h - s) / 2

            var clipBuf = [UInt8](repeating: 0, count: sq * sq * 4)
            var labelBuf = [UInt8](repeating: 0, count: sq * sq * 4)
            if ca > 0 {
                drawClipboard(&clipBuf, imgSize: sq, ax: 0, ay: padY, aw: w, ah: h, color: (255, 255, 255, 255))
            }
            if la > 0 {
                drawLabel(&labelBuf, imgSize: sq, ax: 0, ay: padY, aw: w, ah: h, color: (255, 255, 255, 255))
            }

            // Mirror drawClipboard board interior rect
            let stroke = max(1, Int((Double(s) / 13.5).rounded()))
            var bw = max(8, Int((Double(s) * 0.75).rounded()))
            if (s - bw) % 2 == 1 { bw -= 1 }
            let bx = ox + (s - bw) / 2
            let by = oy + max(stroke + 1, Int((Double(s) * 0.17).rounded()))
            let bh = s - (by - oy) - (s <= 18 ? 0 : max(0, Int((Double(s) * 0.03).rounded())))

            guard let dst = rep.bitmapData else { return }
            let rowBytes = w * 4
            for y in 0..<h {
                let sy = y + padY
                let rowOff = sy * sq * 4
                let dstOff = y * rowBytes
                for x in 0..<w {
                    let i = rowOff + x * 4
                    let inBoard = (x >= bx && x < bx + bw && sy >= by && sy < by + bh)

                    var glowCov = 0.0
                    if !inBoard && glowStrength > 0.02 {
                        var maxA = 0
                        if x > 0 { maxA = max(maxA, Int(clipBuf[i - 4 + 3])) }
                        if x + 1 < w { maxA = max(maxA, Int(clipBuf[i + 4 + 3])) }
                        if sy > 0 { maxA = max(maxA, Int(clipBuf[i - sq * 4 + 3])) }
                        if sy + 1 < sq { maxA = max(maxA, Int(clipBuf[i + sq * 4 + 3])) }
                        glowCov = (Double(maxA) / 255.0) * glowStrength
                    }

                    var r = 0.0, g = 0.0, b = 0.0, a = 0.0
                    if glowCov > 0.0 {
                        r = glowCol.0 * glowCov
                        g = glowCol.1 * glowCov
                        b = glowCol.2 * glowCov
                        a = glowCov
                    }
                    if fillAlpha > 0.0 && inBoard {
                        let inv = 1.0 - fillAlpha
                        r = fillCol.0 * fillAlpha + r * inv
                        g = fillCol.1 * fillAlpha + g * inv
                        b = fillCol.2 * fillAlpha + b * inv
                        a = fillAlpha + a * inv
                    }

                    let cA = (Double(clipBuf[i + 3]) / 255.0) * clipStrength
                    let lA = (Double(labelBuf[i + 3]) / 255.0) * la

                    if cA > 0.0 && lA > 0.0 {
                        let totA = min(1.0, cA + lA)
                        let clW = cA / (cA + lA)
                        let fgW = lA / (cA + lA)
                        let mr = cr * clW + fg.0 * fgW
                        let mg = cg * clW + fg.1 * fgW
                        let mb = cb * clW + fg.2 * fgW
                        let inv = 1.0 - totA
                        r = mr * totA + r * inv
                        g = mg * totA + g * inv
                        b = mb * totA + b * inv
                        a = totA + a * inv
                    } else if cA > 0.0 {
                        let inv = 1.0 - cA
                        r = cr * cA + r * inv
                        g = cg * cA + g * inv
                        b = cb * cA + b * inv
                        a = cA + a * inv
                    } else if lA > 0.0 {
                        let inv = 1.0 - lA
                        r = fg.0 * lA + r * inv
                        g = fg.1 * lA + g * inv
                        b = fg.2 * lA + b * inv
                        a = lA + a * inv
                    }

                    let di = dstOff + x * 4
                    if a > 0.004 {
                        dst[di] = UInt8(min(255.0, max(0.0, (r / a).rounded())))
                        dst[di + 1] = UInt8(min(255.0, max(0.0, (g / a).rounded())))
                        dst[di + 2] = UInt8(min(255.0, max(0.0, (b / a).rounded())))
                        dst[di + 3] = UInt8(min(255.0, max(0.0, (a * 255.0).rounded())))
                    } else {
                        dst[di] = 0; dst[di + 1] = 0; dst[di + 2] = 0; dst[di + 3] = 0
                    }
                }
            }
        }

        fillRectRep(rep1x, w: 22, h: 18)
        fillRectRep(rep2x, w: 44, h: 36)

        let img = NSImage(size: NSSize(width: 22, height: 18))
        img.addRepresentation(rep1x)
        img.addRepresentation(rep2x)
        img.isTemplate = false
        return img
    }

    /// Creates a crisp Retina-ready monochrome template NSImage for the macOS menu bar,
    /// optionally cross-fading from the clipboard glyph (clipAlpha=1) to "2FA" (clipAlpha=0).
    static func menuBarTemplateImage(clipAlpha: Double = 0.0) -> NSImage {
        let ca = max(0.0, min(1.0, clipAlpha))
        let la = 1.0 - ca
        let rep1x = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: 22,
            pixelsHigh: 18,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 22 * 4,
            bitsPerPixel: 32
        )!
        let rep2x = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: 44,
            pixelsHigh: 36,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 44 * 4,
            bitsPerPixel: 32
        )!

        func fillRectRep(_ rep: NSBitmapImageRep, w: Int, h: Int) {
            let sq = max(w, h)
            let padY = max(1, (sq - h) / 2)
            var clipBuf = [UInt8](repeating: 0, count: sq * sq * 4)
            var labelBuf = [UInt8](repeating: 0, count: sq * sq * 4)
            if ca > 0 {
                drawClipboard(&clipBuf, imgSize: sq, ax: 0, ay: padY, aw: w, ah: h, color: (0, 0, 0, 255))
            }
            if la > 0 {
                drawLabel(&labelBuf, imgSize: sq, ax: 0, ay: padY, aw: w, ah: h, color: (0, 0, 0, 255))
            }
            if let dst = rep.bitmapData {
                let rowBytes = w * 4
                let srcStride = sq * 4
                for y in 0..<h {
                    let srcOff = (y + padY) * srcStride
                    let dstOff = y * rowBytes
                    for x in 0..<w {
                        let si = srcOff + x * 4
                        let di = dstOff + x * 4
                        let a = UInt8(min(255.0, (Double(clipBuf[si + 3]) * ca + Double(labelBuf[si + 3]) * la).rounded()))
                        dst[di] = 0
                        dst[di + 1] = 0
                        dst[di + 2] = 0
                        dst[di + 3] = a
                    }
                }
            }
        }

        fillRectRep(rep1x, w: 22, h: 18)
        fillRectRep(rep2x, w: 44, h: 36)

        let img = NSImage(size: NSSize(width: 22, height: 18))
        img.addRepresentation(rep1x)
        img.addRepresentation(rep2x)
        img.isTemplate = true
        return img
    }

    static func badgeImage(size: Int = 128) -> NSImage {
        let rgba = renderBadgeRGBA(size: size)
        guard let cg = makeCGImage(rgba: rgba, width: size, height: size) else {
            return NSImage(size: NSSize(width: size, height: size))
        }
        return NSImage(cgImage: cg, size: NSSize(width: size, height: size))
    }

    static func writePNG(rgba: [UInt8], size: Int, to url: URL) throws {
        guard let cg = makeCGImage(rgba: rgba, width: size, height: size) else {
            throw NSError(domain: "Art", code: 1, userInfo: [NSLocalizedDescriptionKey: "Failed to create CGImage"])
        }
        let rep = NSBitmapImageRep(cgImage: cg)
        guard let png = rep.representation(using: .png, properties: [:]) else {
            throw NSError(domain: "Art", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to encode PNG"])
        }
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url, options: .atomic)
    }

    static func writeIcons(to dir: URL) throws {
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        for sz in [16, 24, 32, 48, 64, 128, 256, 512] {
            let rgba = renderBadgeRGBA(size: sz)
            try writePNG(rgba: rgba, size: sz, to: dir.appendingPathComponent("totp-codes-tray-\(sz).png"))
        }
        try writePNG(rgba: renderTrayRGBA(size: 36, lightPanel: false), size: 36, to: dir.appendingPathComponent("totp-tray-light-glyph.png"))
        try writePNG(rgba: renderTrayRGBA(size: 36, lightPanel: true), size: 36, to: dir.appendingPathComponent("totp-tray-dark-glyph.png"))
    }

    /// Writes a macOS .iconset directory suitable for `iconutil -c icns`.
    static func writeIconset(to dir: URL) throws {
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let specs: [(String, Int)] = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 1024),
        ]
        var cache: [Int: [UInt8]] = [:]
        for (name, sz) in specs {
            let rgba = cache[sz] ?? renderBadgeRGBA(size: sz)
            cache[sz] = rgba
            try writePNG(rgba: rgba, size: sz, to: dir.appendingPathComponent(name))
        }
    }
}
