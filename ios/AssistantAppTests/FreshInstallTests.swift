// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import XCTest
@testable import AssistantApp

/// A key a deleted copy left behind is cleared, and one in use never is.
final class FreshInstallTests: XCTestCase {
    private final class Fake {
        var file = false
        var key = KeychainHelper.Found.item(Data([1]))
        var deletes = true, writes = true
        var deleted = 0

        var world: FreshInstall.World {
            FreshInstall.World(fileThere: { self.file }, key: { self.key },
                               deleteKey: {
                                   self.deleted += 1
                                   if self.deletes { self.key = .nothing }
                                   return self.deletes
                               },
                               writeFile: { self.file = self.writes; return self.writes })
        }
    }

    func testPutOnAgainItClearsTheLastPersonsKeyOnce() {
        let f = Fake()
        XCTAssertEqual(FreshInstall.run(f.world), .cleared)
        XCTAssertEqual(f.key, .nothing)
        f.key = .item(Data([2]))              // paired since
        XCTAssertEqual(FreshInstall.run(f.world), .decidedBefore)
        XCTAssertEqual(f.deleted, 1)
        XCTAssertEqual(f.key, .item(Data([2])))
    }

    func testANewCopyOnlyWritesItsFile() {
        let f = Fake()
        f.key = .nothing
        XCTAssertEqual(FreshInstall.run(f.world), .blank)
        XCTAssertTrue(f.file)
        XCTAssertEqual(f.deleted, 0)
    }

    func testBeforeTheFirstUnlockNothingIsDecided() {
        let f = Fake()
        f.key = .cantTell
        XCTAssertEqual(FreshInstall.run(f.world), .later)
        XCTAssertFalse(f.file)
        XCTAssertEqual(f.deleted, 0)
    }

    func testWhatDidntWorkIsTriedAgain() {
        let f = Fake()
        f.deletes = false
        XCTAssertEqual(FreshInstall.run(f.world), .later)
        XCTAssertFalse(f.file)
        f.deletes = true
        f.writes = false
        XCTAssertEqual(FreshInstall.run(f.world), .later)
        f.writes = true
        XCTAssertEqual(FreshInstall.run(f.world), .blank)
    }

    func testForRealOnThisPhone() {
        XCTAssertTrue(FreshInstall.runOnce())
        XCTAssertTrue(FileManager.default.fileExists(atPath: FreshInstall.file.path))
    }

    func testTheKeychainKeepsReplacesAndForgets() {
        let name = "test-item"
        defer { _ = KeychainHelper.delete(name) }
        XCTAssertTrue(KeychainHelper.delete(name))
        XCTAssertEqual(KeychainHelper.read(name), .nothing)
        for d in [Data([1, 2]), Data([3])] {
            XCTAssertTrue(KeychainHelper.write(d, name))
            XCTAssertEqual(KeychainHelper.read(name), .item(d))
        }
        XCTAssertTrue(KeychainHelper.delete(name))
        XCTAssertEqual(KeychainHelper.read(name), .nothing)
    }
}
