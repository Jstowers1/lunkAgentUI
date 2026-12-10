import SwiftUI
import WebKit

struct ContentView: View {
    @ObservedObject var model: WebModel

    /// Same colour as the WebUI shell, so no light band shows behind the page.
    private let background = Color(red: 17.0 / 255.0, green: 24.0 / 255.0, blue: 39.0 / 255.0)

    var body: some View {
        ZStack(alignment: .top) {
            background.ignoresSafeArea()

            if model.currentURL == nil {
                SetupView(model: model)
            } else {
                // The page pads itself for the keyboard, so SwiftUI must not
                // shrink the web view as well.
                WebView(webView: model.webView)
                    .ignoresSafeArea(.keyboard, edges: .bottom)
            }

            if model.currentURL != nil {
                controls
            }
        }
        .tint(.blue)
        .sheet(isPresented: $model.showSettings) {
            SettingsView(model: model)
        }
    }

    /// Floating controls. The row stays inside the safe area, so the notch
    /// cannot cover it in landscape and one layout serves both orientations.
    private var controls: some View {
        HStack(spacing: 8) {
            Spacer(minLength: 0)
            PillButton(systemImage: "sidebar.right",
                       label: "Workspace files panel",
                       active: model.panelOpen) {
                model.togglePanel()
            }
            PillButton(systemImage: "square.grid.2x2", label: "Panes") {
                model.showPanes = true
            }
            PillButton(systemImage: "arrow.clockwise", label: "Reload") {
                model.reload()
            }
            PillButton(systemImage: "gearshape", label: "Settings") {
                model.showSettings = true
            }
        }
        .padding(.top, 6)
        .padding(.trailing, 12)
        .sheet(isPresented: $model.showPanes) {
            PanesSheet(model: model)
        }
    }
}

/// A small capsule control that floats over the page.
private struct PillButton: View {
    let systemImage: String
    let label: String
    var active = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: systemImage)
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(active ? Color.accentColor : Color.primary)
                .frame(width: 46, height: 34)
                .background(.ultraThinMaterial, in: Capsule())
                .overlay {
                    Capsule().strokeBorder(Color.white.opacity(0.12), lineWidth: 0.5)
                }
                .shadow(color: .black.opacity(0.3), radius: 6, y: 2)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }
}

/// Hands the model-owned WKWebView to UIKit. makeUIView runs once and
/// updateUIView intentionally does nothing, so a fold or rotation never
/// triggers a reload.
struct WebView: UIViewRepresentable {
    let webView: WKWebView

    func makeUIView(context: Context) -> WKWebView { webView }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
}

struct SetupView: View {
    @ObservedObject var model: WebModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("LunkAgent")
                        .font(.largeTitle.bold())
                    Text("Connect to the LunkAgent service on your Hermes host")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .padding(.top, 20)

                TextField("http://host:8788", text: $model.address)
                    .textFieldStyle(.plain)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .onSubmit { model.connect() }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .background(.ultraThinMaterial,
                                in: RoundedRectangle(cornerRadius: 12, style: .continuous))

                Button {
                    model.connect()
                } label: {
                    Text("Connect")
                        .font(.headline)
                        .foregroundStyle(Color.white)
                        .frame(maxWidth: .infinity)
                        .frame(height: 46)
                        .background(Color.accentColor, in: Capsule())
                }
                .buttonStyle(.plain)
                .disabled(connectDisabled)
                .opacity(connectDisabled ? 0.5 : 1)
                .accessibilityLabel("Connect")

                if !model.servers.isEmpty {
                    Text("Recent servers")
                        .font(.headline)
                        .padding(.top, 8)

                    // One chip per saved server. Eight is the cap, so a plain
                    // stack is enough here.
                    ForEach(model.servers, id: \.self) { server in
                        Button {
                            model.select(server)
                        } label: {
                            Text(server)
                                .font(.subheadline)
                                .lineLimit(1)
                                .truncationMode(.middle)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 8)
                                .background(.ultraThinMaterial, in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(server)
                    }
                }
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .scrollDismissesKeyboard(.interactively)
    }

    private var connectDisabled: Bool {
        model.address.trimmingCharacters(in: .whitespaces).isEmpty
    }
}

struct SettingsView: View {
    @ObservedObject var model: WebModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section("Server") {
                    TextField("http://hostname:8787", text: $model.address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .onSubmit { connect() }
                    Button("Connect", action: connect)
                        .disabled(model.address.trimmingCharacters(in: .whitespaces).isEmpty)
                }

                Section("Recent servers") {
                    if model.servers.isEmpty {
                        Text("No saved servers")
                            .foregroundStyle(.secondary)
                    } else {
                        ForEach(model.servers, id: \.self) { server in
                            Button(server) {
                                model.select(server)
                                dismiss()
                            }
                        }
                    }
                }

                Section {
                    Button("Reload") {
                        model.reload()
                        dismiss()
                    }
                    .disabled(model.currentURL == nil)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }

    private func connect() {
        if model.connect() {
            dismiss()
        }
    }
}
