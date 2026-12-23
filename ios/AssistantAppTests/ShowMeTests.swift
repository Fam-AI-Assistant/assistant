// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import ImageIO
import XCTest
@testable import AssistantApp

@MainActor
final class ShowMeTests: TalkCase {
    private func image(_ width: CGFloat, _ height: CGFloat) -> UIImage {
        let f = UIGraphicsImageRendererFormat()
        f.scale = 1
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: f).image { c in
            UIColor.orange.setFill()
            c.fill(CGRect(x: 0, y: 0, width: width, height: height))
        }
    }

    /// As a camera would write it: lying on its side, and saying where it was.
    private func file(_ image: UIImage) -> Data {
        let out = NSMutableData(), to = CGImageDestinationCreateWithData(out, "public.jpeg" as CFString, 1, nil)!
        CGImageDestinationAddImage(to, image.cgImage!, [kCGImagePropertyOrientation: 6,
                                                        kCGImagePropertyGPSDictionary: [kCGImagePropertyGPSLatitude: 1.5, kCGImagePropertyGPSLatitudeRef: "N"]] as CFDictionary)
        CGImageDestinationFinalize(to)
        return out as Data
    }

    private func about(_ jpeg: Data) -> [CFString: Any] {
        CGImageSourceCreateWithData(jpeg as CFData, nil).flatMap { CGImageSourceCopyPropertiesAtIndex($0, 0, nil) } as? [CFString: Any] ?? [:]
    }

    func testItsCutDownAndNeverMadeBigger() {
        XCTAssertEqual(ShowMePhoto.size(CGSize(width: 4000, height: 3000)), CGSize(width: 1600, height: 1200))
        XCTAssertEqual(ShowMePhoto.size(CGSize(width: 300, height: 200)), CGSize(width: 300, height: 200))
        XCTAssertEqual(ShowMePhoto.size(CGSize(width: 1, height: 9000)), CGSize(width: 1, height: 1600))
        XCTAssertNil(ShowMePhoto.jpeg(UIImage()))
        XCTAssertNil(ShowMePhoto.jpeg(Data("not a photo".utf8)))
    }

    func testWhatShowsThroughIsWhite() throws {
        let clear = UIGraphicsImageRenderer(size: CGSize(width: 8, height: 8)).image { _ in }
        let jpeg = try XCTUnwrap(ShowMePhoto.jpeg(try XCTUnwrap(clear.pngData()))), small = try XCTUnwrap(UIImage(data: jpeg)?.cgImage)
        var dot = [UInt8](repeating: 0, count: 4)
        CGContext(data: &dot, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4, space: CGColorSpaceCreateDeviceRGB(),
                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.draw(small, in: CGRect(x: 0, y: 0, width: 1, height: 1))
        XCTAssertGreaterThan(dot[0], 250)
    }

    func testItComesOutUprightAndSaysNothingOfWhereItWas() throws {
        let was = file(image(2000, 1000))
        XCTAssertNotNil(about(was)[kCGImagePropertyGPSDictionary])
        let jpeg = try XCTUnwrap(ShowMePhoto.jpeg(was)), now = about(jpeg)
        XCTAssertNil(now[kCGImagePropertyGPSDictionary])
        XCTAssertEqual(now[kCGImagePropertyPixelWidth] as? Int, 800)
        XCTAssertEqual(now[kCGImagePropertyPixelHeight] as? Int, 1600)
        XCTAssertTrue([nil, 1].contains(now[kCGImagePropertyOrientation] as? Int))
        XCTAssertEqual([jpeg.prefix(3), jpeg.suffix(2)], [Data([0xff, 0xd8, 0xff]), Data([0xff, 0xd9])])       // what the Mac looks for
    }

    func testAPhotoGoesWithItsQuestionAndIsKeptUntilItsAnswered() async throws {
        let jpeg = try XCTUnwrap(ShowMePhoto.jpeg(image(20, 20)))
        TalkingMac.does["POST /photo"] = { _ in .begins([Sent.j(["heard": "is it ripe"]), Sent.j(["said": "Not yet.", "n": 1])]) }
        talk.show(jpeg, " is it ripe ")
        await until("it's being answered") { pieces == [["is it ripe", "Not yet."]] }
        let sent = try XCTUnwrap(TalkingMac.all("POST /photo").first), id = talk.newest
        XCTAssertEqual(sent.said["photo"] as? String, jpeg.base64EncodedString())
        XCTAssertEqual([sent.said["text"] as? String, sent.said["id"] as? String], ["is it ripe", id])
        XCTAssertTrue(talk.turns[0].photo)
        XCTAssertEqual(talk.lastWords, "Not yet.")
        XCTAssertEqual(KeptSpeech(folder: folder).read(id, .photo), jpeg)
        TalkingMac.more("POST /photo", [Sent.j(["done": "answered"])], ends: true)
        await until("it's over") { !talk.isOn }
        XCTAssertNil(KeptSpeech(folder: folder).read(id, .photo))
    }

    func testOneTheMacLostGoesAgainWithItsPhoto() async throws {
        let jpeg = try XCTUnwrap(ShowMePhoto.jpeg(image(20, 20)))
        TalkingMac.does["POST /photo"] = { _ in .ends([Sent.j(["heard": "What's this?"]), Sent.j(["done": "lost"])]) }
        talk.show(jpeg, "")
        await until("it's lost") { talk.turns.first?.state == .waits(.lost) }
        XCTAssertEqual(talk.stuck?.id, talk.newest)
        open()                                                              // closed, and opened again
        XCTAssertEqual(talk.turns.map(\.photo), [true])
        TalkingMac.does["POST /photo"] = { _ in .begins([]) }
        talk.sendAgain(talk.turns[0].id)
        await until("it's sent") { TalkingMac.all("POST /photo").count == 2 }
        let both = TalkingMac.all("POST /photo").map(\.said)
        XCTAssertNotEqual(both[0]["id"] as? String, both[1]["id"] as? String)
        XCTAssertEqual(both.map { $0["photo"] as? String }, Array(repeating: jpeg.base64EncodedString(), count: 2))
        XCTAssertEqual(both.map { $0["text"] as? String }, ["What's this?", "What's this?"])
        XCTAssertNil(talk.stuck)
        talk.throwAway(talk.newest)
    }
}
