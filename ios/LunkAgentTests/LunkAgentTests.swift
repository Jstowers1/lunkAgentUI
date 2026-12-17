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
        XCTAssertTrue(js.contains("--keyboard-bottom-inset"))
        XCTAssertTrue(js.contains("focusin"))
        // The page must not ask for an address the app already has.
        XCTAssertTrue(js.contains("lunkagent.config"))
        XCTAssertTrue(js.contains("location.origin"))
    }

    func testTogglePanelUsesThePageToggle() {
        // The page's own toggle keeps its stored mode in sync and lets the
        // button close the panel as well as open it.
        XCTAssertTrue(LunkAgentJS.togglePanel.contains("toggleWorkspacePanel()"))
    }

    func testPanelStateReadsTheRenderedButton() {
        // State comes from the page, not a cached flag, so a swipe-close shows.
        // The reader lives in bootstrap, which is injected on every page.
        XCTAssertTrue(LunkAgentJS.bootstrap.contains("aria-pressed"))
        XCTAssertTrue(LunkAgentJS.bootstrap.contains("lunkPanelState"))
        XCTAssertTrue(LunkAgentJS.panelState.contains("lunkPanelState"))
    }

    func testKeyboardInsetPassesTheHeight() {
        XCTAssertTrue(LunkAgentJS.keyboardInset(320).contains("lunkSetKeyboardInset(320)"))
        XCTAssertTrue(LunkAgentJS.keyboardInset(0).contains("lunkSetKeyboardInset(0)"))
    }

    func testNormalizeURLAddsSchemeAndDropsTrailingSlash() {
        XCTAssertEqual(LunkAgentJS.normalizeURL("lunkserver:8788")?.absoluteString,
                       "http://lunkserver:8788")
        XCTAssertEqual(LunkAgentJS.normalizeURL("  http://hermes.example:8787/ ")?.absoluteString,
                       "http://hermes.example:8788")
        XCTAssertEqual(LunkAgentJS.normalizeURL("https://hermes.example.com")?.absoluteString,
                       "https://hermes.example.com")
    }

    /// 8787 is the Hermes WebUI and 404s every app path; it becomes 8788.
    func testNormalizeURLRepairsTheWebUIPort() {
        XCTAssertEqual(LunkAgentJS.normalizeURL("lunkserver:8787")?.absoluteString,
                       "http://lunkserver:8788")
        XCTAssertEqual(LunkAgentJS.normalizeURL("http://100.64.0.5:8788")?.port, 8788)
    }

    func testNormalizeURLRejectsBadInput() {
        XCTAssertNil(LunkAgentJS.normalizeURL(""))
        XCTAssertNil(LunkAgentJS.normalizeURL("   "))
        XCTAssertNil(LunkAgentJS.normalizeURL("ftp://example.com"))
    }
}
