import XCTest

/// Runs as a logic test: LunkAgentJS.swift is compiled into this bundle, so no
/// simulator app host is needed.
final class LunkAgentTests: XCTestCase {

    func testInjectedScriptCarriesTheDesktopHooks() {
        let js = LunkAgentJS.bootstrap
        XCTAssertTrue(js.contains("classList.add('dark')"))
        XCTAssertTrue(js.contains("lunk-vertical"))
        XCTAssertTrue(js.contains("addEventListener('resize'"))
        XCTAssertTrue(js.contains("messageHandlers.lunkNotify"))
        XCTAssertTrue(js.contains("sendBrowserNotification"))
    }

    func testWorkspacePanelToggleSendsBothStates() {
        let open = LunkAgentJS.workspacePanel(isOpen: true)
        XCTAssertTrue(open.contains("hermes-webui-workspace-panel', 'open'"))
        XCTAssertTrue(open.contains("workspacePanel = 'open'"))
        XCTAssertTrue(open.contains(".workspace-panel-edge-toggle"))

        let closed = LunkAgentJS.workspacePanel(isOpen: false)
        XCTAssertTrue(closed.contains("hermes-webui-workspace-panel', 'closed'"))
        XCTAssertTrue(closed.contains("workspacePanel = 'closed'"))
        XCTAssertTrue(closed.contains(".workspace-panel-edge-toggle"))
    }

    func testNormalizeURLAddsSchemeAndDropsTrailingSlash() {
        XCTAssertEqual(LunkAgentJS.normalizeURL("lunkserver:8787")?.absoluteString,
                       "http://lunkserver:8787")
        XCTAssertEqual(LunkAgentJS.normalizeURL("  http://hermes.example:8787/ ")?.absoluteString,
                       "http://hermes.example:8787")
        XCTAssertEqual(LunkAgentJS.normalizeURL("https://hermes.example.com")?.absoluteString,
                       "https://hermes.example.com")
    }

    func testNormalizeURLRejectsBadInput() {
        XCTAssertNil(LunkAgentJS.normalizeURL(""))
        XCTAssertNil(LunkAgentJS.normalizeURL("   "))
        XCTAssertNil(LunkAgentJS.normalizeURL("ftp://example.com"))
    }
}
