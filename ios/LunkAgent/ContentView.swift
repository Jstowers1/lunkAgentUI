import SwiftUI
import WebKit

struct ContentView: View {
    @ObservedObject var model: WebModel

    var body: some View {
        NavigationStack {
            Group {
                if model.currentURL == nil {
                    SetupView(model: model)
                } else {
                    GeometryReader { geometry in
                        WebView(webView: model.webView)
                            .onAppear { model.isNarrow = geometry.size.width < 700 }
                            .onChange(of: geometry.size) { _, size in
                                model.isNarrow = size.width < 700
                            }
                    }
                }
            }
            .navigationTitle("LunkAgent")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .sheet(isPresented: $model.showSettings) {
                SettingsView(model: model)
            }
        }
        .tint(.blue)
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .topBarLeading) {
            Button {
                model.togglePanel()
            } label: {
                if model.isNarrow {
                    Image(systemName: "sidebar.right")
                } else {
                    Label("Files", systemImage: "sidebar.right")
                }
            }
            .disabled(model.currentURL == nil)
            .accessibilityLabel("Workspace files panel")
        }
        ToolbarItemGroup(placement: .topBarTrailing) {
            Button {
                model.reload()
            } label: {
                Image(systemName: "arrow.clockwise")
            }
            .disabled(model.currentURL == nil)
            .accessibilityLabel("Reload")

            Button {
                model.showSettings = true
            } label: {
                Image(systemName: "gearshape")
            }
            .accessibilityLabel("Settings")
        }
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
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Text("LunkAgent")
                    .font(.largeTitle.bold())
                Text("Connect to a Hermes WebUI server")
                    .foregroundStyle(.secondary)
            }

            TextField("http://hostname:8787", text: $model.address)
                .textFieldStyle(.roundedBorder)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .onSubmit { model.connect() }

            Button("Connect") {
                model.connect()
            }
            .buttonStyle(.borderedProminent)
            .disabled(model.address.trimmingCharacters(in: .whitespaces).isEmpty)

            if !model.servers.isEmpty {
                Text("Recent servers")
                    .font(.headline)
                    .padding(.top, 8)

                ScrollView {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(model.servers, id: \.self) { server in
                            Button(server) {
                                model.select(server)
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }

            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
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
