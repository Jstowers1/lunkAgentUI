import Foundation

/// JavaScript injected into the WebUI plus the URL normalizer.
///
/// This file imports only Foundation and is compiled into both the app and the
/// test target, so the unit tests can run without hosting the app.
enum LunkAgentJS {

    /// Injected at document end on every navigation. Port of theme/inject.js:
    /// dark class, narrow/vertical class, streaming scroll pin, notification
    /// bridge (sound is native on iOS), and the title dot attention signal.
    static let bootstrap: String = #"""
    (function () {
      'use strict';

      var el = document.documentElement;
      el.classList.add('dark');

      // Paint past the app shell. Without this the page body can be lighter
      // than the shell and shows a band under the notch or above the keyboard.
      try {
        if (!document.getElementById('lunk-ios-css')) {
          var css = document.createElement('style');
          css.id = 'lunk-ios-css';
          css.textContent = 'html,body{background:#111827 !important;}' +
                            'body{overscroll-behavior-y:none;}' +
                            // Leave room for the two floating shell buttons that
                            // sit over the page header at the top right.
                            'header.safe-t > div{padding-right:104px;}' +
                            // A long unbroken token inside the composer must
                            // wrap, never scroll sideways under the caret.
                            'textarea{overflow-x:hidden !important;white-space:pre-wrap;overflow-wrap:anywhere;}' +
                            'pre{max-width:100%;overflow-x:auto;}' +
                            'table{display:block;max-width:100%;overflow-x:auto;}';
          (document.head || el).appendChild(css);
        }
      } catch (e) {}

      // Portrait and narrow detection by real viewport size, not media queries.
      // The Duo switches cover -> inner display without a classic rotation, so
      // visualViewport is observed as well as window resize.
      function updateVertical() {
        var w = window.innerWidth;
        var h = window.innerHeight;
        if (h > w || w < 700) {
          el.classList.add('lunk-vertical');
        } else {
          el.classList.remove('lunk-vertical');
        }
      }
      updateVertical();
      window.addEventListener('resize', updateVertical);
      if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', updateVertical);
      }

      // The WebUI pads the composer with --keyboard-bottom-inset on touch
      // devices, but WKWebView never sets it. Native writes it from the
      // keyboard frame instead of resizing the whole web view.
      window.lunkSetKeyboardInset = function (px) {
        try {
          el.style.setProperty('--keyboard-bottom-inset', px + 'px');
        } catch (e) {}
      };

      // Keep the focused field visible. WebKit does this for inputs it owns,
      // not for a fixed composer, so nudge it after the keyboard settles.
      document.addEventListener('focusin', function (e) {
        var t = e.target;
        if (!t || !t.scrollIntoView) { return; }
        setTimeout(function () {
          try { t.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (err) {}
        }, 350);
      });

      // Panel state, read from the page so a panel closed by a swipe, by the
      // page itself, or by the chat tap-out does not desync the native button.
      // The live mode variable wins because the toggle button's aria-pressed
      // attribute is not always rewritten.
      window.lunkPanelState = function () {
        try {
          if (typeof _workspacePanelMode !== 'undefined') {
            return _workspacePanelMode !== 'closed';
          }
          var b = document.getElementById('btnWorkspacePanelToggle');
          if (b) { return b.getAttribute('aria-pressed') === 'true'; }
        } catch (e) {}
        return null;
      };

      // Streaming scroll pin. A programmatic scrollTop write is misread as a
      // user scroll up during streaming, so force the pinned state while a
      // stream is active. Same patch the desktop client injects.
      function isStreaming() {
        try { return (typeof S !== 'undefined' && S && (S.busy || S.activeStreamId)); }
        catch (e) {}
        try { return document.body.getAttribute('data-busy') === '1'; }
        catch (e) {}
        return false;
      }

      function patchScrollSnapshot() {
        if (window._lunkSnapPatched || typeof _captureMessageScrollSnapshot !== 'function') { return; }
        window._lunkSnapPatched = true;
        var origCapture = _captureMessageScrollSnapshot;
        _captureMessageScrollSnapshot = function () {
          var snap = origCapture.apply(this, arguments);
          if (snap && isStreaming()) {
            snap.pinned = true;
            snap.userUnpinned = false;
          }
          return snap;
        };
        if (typeof send === 'function' && !window._lunkSendPatched) {
          window._lunkSendPatched = true;
          var origSend = send;
          send = function () {
            var ret = origSend.apply(this, arguments);
            setTimeout(function () {
              if (typeof scrollToBottom === 'function') { scrollToBottom(); }
            }, 300);
            return ret;
          };
        }
      }
      patchScrollSnapshot();
      setTimeout(patchScrollSnapshot, 2000);

      //Hand the page the address it already loaded from, so the app does not
      //ask for it a second time on top of the native setup screen.
      try {
        if (!window.__lunkStored && location.protocol.indexOf('http') === 0) {
          window.__lunkStored = true;
          var cfgKey = 'lunkagent.config';
          if (!localStorage.getItem(cfgKey)) {
            localStorage.setItem(cfgKey, JSON.stringify({
              server: location.origin,
              cwd: '',
              limits: {}
            }));
          }
        }
      } catch (e) {}

      // Notification bridge: the WebUI calls sendBrowserNotification, native
      // posts a local notification so iOS plays the sound and shows a banner.
      function wrapNotify() {
        if (typeof sendBrowserNotification === 'function' && !window._lunkNotifyWrapped) {
          window._lunkNotifyWrapped = true;
          var origNotify = sendBrowserNotification;
          sendBrowserNotification = function (title, body) {
            try {
              window.webkit.messageHandlers.lunkNotify.postMessage({
                title: title || '',
                body: body || ''
              });
            } catch (e) {}
            return origNotify.apply(this, arguments);
          };
        }
      }
      wrapNotify();
      setTimeout(wrapNotify, 2000);
      setTimeout(wrapNotify, 5000);

      // The WebUI prefixes document.title with a dot when attention is needed.
      function watchTitle(node) {
        if (!node || !window.MutationObserver) { return; }
        new MutationObserver(function () {
          var t = document.title || '';
          if (t.indexOf('\u25CF') === 0) {
            try {
              window.webkit.messageHandlers.lunkNotify.postMessage({
                title: 'attention',
                body: t.replace(/^\u25CF\s*/, '')
              });
            } catch (e) {}
          }
        }).observe(node, { childList: true });
      }
      var titleEl = document.querySelector('title');
      if (titleEl) {
        watchTitle(titleEl);
      } else {
        document.addEventListener('DOMContentLoaded', function () {
          watchTitle(document.querySelector('title'));
        });
      }
    })();
    """#

    /// Flips the WebUI workspace panel and returns the state it ended in.
    /// Uses the page's own toggle, which flips when called with no argument,
    /// so the button closes as well as opens and the page's mode stays in sync.
    static let togglePanel: String = """
    (function () {
      try {
        if (typeof toggleWorkspacePanel === 'function') { toggleWorkspacePanel(); }
      } catch (e) {}
      return window.lunkPanelState ? window.lunkPanelState() : null;
    })();
    """

    /// Live panel state, read from the page instead of a cached flag.
    static let panelState: String = """
    (function () {
      try { return window.lunkPanelState ? window.lunkPanelState() : null; }
      catch (e) { return null; }
    })();
    """

    /// Pads the composer above the keyboard. Height is in points.
    static func keyboardInset(_ height: Double) -> String {
        let px = max(0, height.rounded())
        let scroll = px > 0 ? "if(typeof scrollToBottom==='function'){scrollToBottom();}" : ""
        return "window.lunkSetKeyboardInset && window.lunkSetKeyboardInset(\(Int(px))); \(scroll)"
    }

    /// Accepts host:port or a full http(s) URL and returns a normalized URL.
    /// Mirrors normalize_url() in lunkagent.py.
    static func normalizeURL(_ raw: String) -> URL? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") {
            text = "http://" + text
        }
        while text.hasSuffix("/") {
            text.removeLast()
        }
        guard let url = URL(string: text),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host != nil else {
            return nil
        }
        //Port 8787 is the Hermes WebUI, which answers 404 to every path this
        //app calls. Move it to the LunkAgent service, as the desktop does.
        if url.port == 8787, var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) {
            parts.port = 8788
            if let fixed = parts.url { return fixed }
        }
        return url
    }
}
