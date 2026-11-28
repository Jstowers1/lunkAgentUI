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

    /// Opens or closes the WebUI workspace/files panel. Wired to the toolbar
    /// button so the files pane is reachable on the Duo cover screen.
    static func workspacePanel(isOpen: Bool) -> String {
        let state = isOpen ? "open" : "closed"
        return """
        (function () {
          try {
            localStorage.setItem('hermes-webui-workspace-panel', '\(state)');
            document.documentElement.dataset.workspacePanel = '\(state)';
            var toggle = document.querySelector('.workspace-panel-edge-toggle');
            if (toggle) { toggle.click(); }
          } catch (e) {}
        })();
        """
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
        return url
    }
}
