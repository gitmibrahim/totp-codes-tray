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

    /// Creates a crisp Retina-ready monochrome template NSImage for the macOS menu bar.
    static func menuBarTemplateImage() -> NSImage {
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
            var buf = [UInt8](repeating: 0, count: sq * sq * 4)
            let padY = max(1, (sq - h) / 2)
            drawLabel(&buf, imgSize: sq, ax: 0, ay: padY, aw: w, ah: h, color: (0, 0, 0, 255))
            if let dst = rep.bitmapData {
                let rowBytes = w * 4
                let srcStride = sq * 4
                for y in 0..<h {
                    let srcOff = (y + padY) * srcStride
                    let dstOff = y * rowBytes
                    for i in 0..<rowBytes {
                        dst[dstOff + i] = buf[srcOff + i]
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
