import AppKit
import Vision
import PDFKit

func recognize(_ image: NSImage) throws {
    guard let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    do { try VNImageRequestHandler(cgImage: cg).perform([request]) } catch { exit(2) }
    for line in request.results ?? [] {
        if let text = line.topCandidates(1).first?.string { print(text) }
    }
}

let data = FileHandle.standardInput.readDataToEndOfFile()
if data.starts(with: Data("%PDF".utf8)), let pdf = PDFDocument(data: data) {
    for index in 0..<min(2, pdf.pageCount) {
        guard let page = pdf.page(at: index) else { continue }
        if let text = page.string, text.count > 40 { print(text) }
        else { try recognize(page.thumbnail(of: NSSize(width: 1800, height: 1800), for: .mediaBox)) }
    }
} else if let source = CGImageSourceCreateWithData(data as CFData, nil) {
    let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceThumbnailMaxPixelSize: 2400, kCGImageSourceCreateThumbnailWithTransform: true]
    if let thumb = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) {
        try recognize(NSImage(cgImage: thumb, size: .zero))
    }
}
