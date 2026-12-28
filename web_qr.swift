// Reads an address on stdin, writes its QR code as PNG on stdout. The address carries a one-time code, so it
// never appears in an argument or a file.
import CoreImage
import Foundation

let text = FileHandle.standardInput.readDataToEndOfFile()
guard !text.isEmpty, text.count < 1000, let filter = CIFilter(name: "CIQRCodeGenerator") else { exit(1) }
filter.setValue(text, forKey: "inputMessage")
filter.setValue("M", forKey: "inputCorrectionLevel")
guard let image = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)) else { exit(1) }
let white = CIImage(color: .white).cropped(to: image.extent.insetBy(dx: -32, dy: -32))
guard let png = CIContext().pngRepresentation(of: image.composited(over: white), format: .RGBA8,
                                              colorSpace: CGColorSpaceCreateDeviceRGB()) else { exit(1) }
FileHandle.standardOutput.write(png)
