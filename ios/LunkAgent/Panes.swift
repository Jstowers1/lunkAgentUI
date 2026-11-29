import Foundation
import SwiftUI

/// Usage and Subagents panes, read from the Hermes WebUI API.
/// Field names match the desktop panes in lunkagent_usage.py and lunkagent_swarm.py.
struct PanesSheet: View {
    @ObservedObject var model: WebModel
    @Environment(\.dismiss) private var dismiss

    @State private var pane: Pane = .usage
    @State private var usage: UsageTotals?
    @State private var subagents: [SubagentRow] = []
    @State private var errorText: String?
    @State private var isLoading = false

    init(model: WebModel) {
        self.model = model
    }

    var body: some View {
        NavigationStack {
            Group {
                if apiBase == nil {
                    Text("Not connected")
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    VStack(spacing: 0) {
                        Picker("Pane", selection: $pane) {
                            Text("Usage").tag(Pane.usage)
                            Text("Subagents").tag(Pane.subagents)
                        }
                        .pickerStyle(.segmented)
                        .padding(.horizontal)
                        .padding(.vertical, 8)

                        if let errorText {
                            Text(errorText)
                                .font(.footnote).foregroundStyle(.red).lineLimit(1)
                                .padding(.horizontal)
                        }

                        List {
                            if pane == .usage {
                                usageContent
                            } else if subagents.isEmpty {
                                Text(isLoading ? "Loading" : "No subagents yet")
                                    .foregroundStyle(.secondary)
                            } else {
                                ForEach(subagents) { child in
                                    HStack(spacing: 10) {
                                        Circle()
                                            .fill(child.isLive ? Color.green : Color.secondary.opacity(0.4))
                                            .frame(width: 8, height: 8)
                                            .accessibilityLabel(Text(child.isLive ? "Live" : "Idle"))
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(child.title).lineLimit(1)
                                            Text(child.detail)
                                                .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                                        }
                                    }
                                }
                            }
                        }
                        .listStyle(.insetGrouped)
                        .refreshable { await load() }
                    }
                }
            }
            .navigationTitle("Panes")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
        }
        .task { await load() }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .cancellationAction) {
            Button("Done") { dismiss() }
        }
        ToolbarItem(placement: .topBarTrailing) {
            Button {
                Task { await load() }
            } label: {
                Image(systemName: "arrow.clockwise")
            }
            .disabled(apiBase == nil || isLoading)
            .accessibilityLabel("Refresh")
        }
    }

    @ViewBuilder
    private var usageContent: some View {
        if let usage {
            Section("Windows") {
                ForEach(usage.buckets) { $0 }
            }
            if !usage.models.isEmpty {
                Section("Top models") {
                    ForEach(usage.models) { $0 }
                }
            }
        } else if isLoading {
            ProgressView()
        } else {
            Text("No usage recorded").foregroundStyle(.secondary)
        }
    }

    //MARK: Networking

    /// Scheme, host and port only, so a path on the WebUI URL is dropped.
    private var apiBase: URL? {
        guard let url = model.currentURL, let scheme = url.scheme,
              let host = url.host else { return nil }
        var parts = URLComponents()
        parts.scheme = scheme
        parts.host = host
        parts.port = url.port
        return parts.url
    }

    private func fetch(_ path: String, query: String? = nil) async throws -> [String: Any] {
        guard let base = apiBase else { throw paneError("Not connected") }
        var parts = URLComponents(url: base, resolvingAgainstBaseURL: false)
        parts?.path = path
        parts?.query = query
        guard let url = parts?.url else { throw paneError("Bad server address") }

        let (data, response) = try await URLSession.shared.data(from: url)
        guard (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw paneError("Unexpected answer from the server")
        }
        return json
    }

    @MainActor
    private func load() async {
        guard apiBase != nil else {
            errorText = "Not connected"
            return
        }
        isLoading = true
        errorText = nil
        do {
            let insights = try await fetch("/api/insights", query: "days=30")
            usage = UsageTotals(insights)
            let sessions = try await fetch("/api/sessions", query: "limit=200&include_archived=0")
            subagents = SubagentRow.rows(from: sessions["sessions"])
        } catch {
            errorText = error.localizedDescription
        }
        isLoading = false
    }
}

private enum Pane: Hashable {
    case usage
    case subagents
}

private func paneError(_ text: String) -> NSError {
    NSError(domain: "Panes", code: 1, userInfo: [NSLocalizedDescriptionKey: text])
}

/// One display row: a title, a caption and a trailing value.
private struct Row: View, Identifiable {
    let title: String
    let caption: String
    let value: String

    var id: String { title }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).lineLimit(1)
                Text(caption).font(.caption).foregroundStyle(.secondary).monospacedDigit()
            }
            Spacer(minLength: 8)
            Text(value).monospacedDigit()
        }
    }
}

/// Today, 7 day and 30 day totals, folded from daily_tokens.
private struct UsageTotals {
    let buckets: [Row]
    let models: [Row]

    init(_ json: [String: Any]) {
        let days = (json["daily_tokens"] as? [[String: Any]] ?? []).sorted {
            ($0["date"] as? String ?? "") < ($1["date"] as? String ?? "")
        }
        buckets = [
            Self.bucket("Today", Array(days.suffix(1))),
            Self.bucket("Last 7 days", Array(days.suffix(7))),
            Self.bucket("Last 30 days", days),
        ]

        let rows = json["models"] as? [[String: Any]] ?? []
        let prompt: ([String: Any]) -> Double = {
            number($0["input_tokens"]) + number($0["cache_read_tokens"])
        }
        let total = max(rows.reduce(0.0) { $0 + prompt($1) }, 1)
        models = rows.sorted { prompt($0) > prompt($1) }.prefix(5).map { row in
            Row(title: row["model"] as? String ?? "unknown",
                caption: "\(shortTokens(prompt(row))) prompt",
                value: String(format: "%.1f%%", prompt(row) / total * 100))
        }
    }

    private static func bucket(_ label: String, _ days: [[String: Any]]) -> Row {
        let prompt = days.reduce(0.0) {
            $0 + number($1["input_tokens"]) + number($1["cache_read_tokens"])
        }
        let output = days.reduce(0.0) { $0 + number($1["output_tokens"]) }
        let cost = days.reduce(0.0) { $0 + number($1["cost"]) }
        return Row(title: label,
                   caption: "\(shortTokens(prompt)) prompt · \(shortTokens(output)) output",
                   value: String(format: "$%.2f", cost))
    }
}

/// One delegated child, from a session row with source_tag "subagent".
private struct SubagentRow: Identifiable {
    let id: String
    let title: String
    let messages: Int
    let active: Date?

    /// A child counts as live while it moved within the last three minutes.
    var isLive: Bool { active.map { Date().timeIntervalSince($0) < 180 } ?? false }

    var detail: String {
        active.map { "\(messages) messages · \(ago($0))" } ?? "\(messages) messages"
    }

    static func rows(from value: Any?) -> [SubagentRow] {
        let list = value as? [[String: Any]] ?? []
        return list.filter { $0["source_tag"] as? String == "subagent" }.map { row in
            let id = row["session_id"] as? String ?? ""
            let title = (row["title"] as? String ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let stamp = max(number(row["last_message_at"]), number(row["updated_at"]))
            return SubagentRow(id: id,
                               title: title.isEmpty ? "Untitled subagent" : title,
                               messages: Int(number(row["message_count"])),
                               active: stamp > 0 ? Date(timeIntervalSince1970: stamp) : nil)
        }
        .filter { !$0.id.isEmpty }
        .sorted { ($0.active ?? .distantPast) > ($1.active ?? .distantPast) }
    }
}

//MARK: Formatting

private func number(_ value: Any?) -> Double {
    (value as? NSNumber)?.doubleValue ?? 0
}

private func shortTokens(_ value: Double) -> String {
    if value >= 1_000_000_000 { return String(format: "%.2fB", value / 1_000_000_000) }
    if value >= 1_000_000 { return String(format: "%.1fM", value / 1_000_000) }
    if value >= 1_000 { return String(format: "%.0fK", value / 1_000) }
    return String(format: "%.0f", value)
}

private func ago(_ date: Date) -> String {
    let seconds = max(0, Date().timeIntervalSince(date))
    if seconds < 60 { return "just now" }
    if seconds < 3_600 { return "\(Int(seconds / 60))m ago" }
    if seconds < 86_400 { return "\(Int(seconds / 3_600))h ago" }
    return "\(Int(seconds / 86_400))d ago"
}
