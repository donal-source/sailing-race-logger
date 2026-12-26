import SwiftUI
import UIKit

@main
struct SailingRaceLoggerApp: App {
    @StateObject private var recorder = Recorder()
    @Environment(\.scenePhase) private var phase
    var body: some Scene {
        WindowGroup {
            LoggerView(recorder:recorder)
                .onChange(of:phase) { value in
                    switch value {
                    case .active: recorder.lifecycle("active")
                    case .inactive: recorder.lifecycle("inactive")
                    case .background: recorder.lifecycle("background")
                    @unknown default: recorder.lifecycle("unknown")
                    }
                }
        }
    }
}

private struct ShareSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context:Context) -> UIActivityViewController {
        UIActivityViewController(activityItems:[url],applicationActivities:nil)
    }
    func updateUIViewController(_ controller:UIActivityViewController,context:Context) {}
}
private struct ShareItem: Identifiable {
    let url: URL
    var id: String {url.path}
}
struct LoggerView: View {
    @ObservedObject var recorder: Recorder
    @AppStorage("boat") private var boat=""
    @AppStorage("mount") private var mount=""
    @AppStorage("event") private var event=""
    @AppStorage("team") private var team=""
    @AppStorage("fullRate") private var full=true
    @AppStorage("keepAwake") private var keepAwake=false
    @State private var countdown=5
    @State private var stopConfirmation=false
    @State private var toDelete:URL?
    @State private var share:ShareItem?
    private var locked:Bool {recorder.active || recorder.busy}
    var body: some View {
        NavigationView {
            ScrollView {
                VStack(alignment:.leading,spacing:22) {
                    statusPanel
                    if recorder.active {
                        controls
                    } else {
                        setup
                        sessions
                    }
                    Text("Recording only • no tactical display. Test locked-screen recording on this device before racing.")
                        .font(.footnote).foregroundColor(.secondary)
                }.padding(18)
            }.navigationTitle("Sailing Race Logger")
                .navigationBarTitleDisplayMode(.inline)
        }.navigationViewStyle(.stack)
            .confirmationDialog("Stop recording?",isPresented:$stopConfirmation,titleVisibility:.visible) {
                Button("Save and stop",role:.destructive){recorder.stop()}
                Button("Keep recording",role:.cancel){}
            }
            .confirmationDialog("Permanently delete this recording?",isPresented:Binding(get:{toDelete != nil},set:{if !$0 {toDelete=nil}}),titleVisibility:.visible) {
                Button("Delete",role:.destructive){if let url=toDelete{recorder.delete(url)};toDelete=nil}
                Button("Cancel",role:.cancel){toDelete=nil}
            }
            .onChange(of:recorder.exported){url in if let url=url{share=ShareItem(url:url)}}
            .sheet(item:$share,onDismiss:{recorder.clearExport()}){item in ShareSheet(url:item.url)}
    }
    private var statusPanel: some View {
        VStack(alignment:.leading,spacing:10) {
            HStack {
                Circle().fill(recorder.active ? Color.green : Color.secondary).frame(width:10,height:10)
                Text(recorder.active ? "RECORDING" : (recorder.busy ? "WORKING" : "STANDBY")).font(.subheadline.weight(.semibold))
                Spacer()
                if recorder.active {
                    Text(String(format:"%02d:%02d:%02d",recorder.elapsed/3600,(recorder.elapsed/60)%60,recorder.elapsed%60))
                        .font(.system(.title2,design:.monospaced))
                }
            }
            Text(recorder.status).font(.body).accessibilityLabel("Recorder status: "+recorder.status)
            if !recorder.active {
                Text(recorder.permission).font(.footnote).foregroundColor(.secondary)
            }
        }.padding(16).frame(maxWidth:.infinity,alignment:.leading)
            .background(Color(uiColor:.secondarySystemGroupedBackground)).cornerRadius(12)
    }
    private var setup: some View {
        VStack(alignment:.leading,spacing:12) {
            Text("Session").font(.title2.bold())
            Group {
                TextField("Boat name or sail number",text:$boat)
                TextField("Mount ID (e.g. port-v1)",text:$mount)
                TextField("Event code",text:$event).textInputAutocapitalization(.characters)
                TextField("Team (optional)",text:$team)
            }.textFieldStyle(.roundedBorder)
            Toggle("Full-rate capture",isOn:$full)
            Toggle("Keep screen awake (fallback)",isOn:$keepAwake)
            Text("Screen lock is not yet validated on iOS. The fallback keeps the app visible and prevents auto-lock; it uses more battery.")
                .font(.footnote).foregroundColor(.secondary)
            Button("Allow precise location"){recorder.requestPermission()}.buttonStyle(.bordered)
            Button {
                recorder.start(SessionOptions(boat:boat,mount:mount,event:event,team:team,full:full,keepAwake:keepAwake))
            } label: {
                Label("Start recording",systemImage:"record.circle").frame(maxWidth:.infinity,minHeight:44)
            }.buttonStyle(.borderedProminent).tint(.blue)
        }.disabled(locked)
    }
    private var controls: some View {
        VStack(alignment:.leading,spacing:12) {
            Text("Race markers").font(.title2.bold())
            Picker("Prestart duration",selection:$countdown){ForEach([1,2,3,4,5,6,10],id:\.self){Text("\($0) min").tag($0)}}.pickerStyle(.menu)
            action("Mark prestart (\(countdown) min)") {recorder.mark("prestart_armed",seconds:countdown*60)}
            HStack {
                action("Observed start"){recorder.mark("observed_start")}
                action("Cancel prestart"){recorder.mark("prestart_cancelled")}
            }
            action("Mark race finish"){recorder.mark("race_finish")}
            Divider()
            Text("Mount calibration").font(.headline)
            Text("Hold level, then hold starboard-down 10–60°. Press each marker and remain still for at least 8 seconds.")
                .font(.footnote).foregroundColor(.secondary)
            action("Mark upright pose"){recorder.mark("calibration_upright")}
            action("Mark starboard-down pose"){recorder.mark("calibration_starboard_down")}
            if !recorder.markerStatus.isEmpty {Text(recorder.markerStatus).font(.subheadline).foregroundColor(.secondary)}
            Button(role:.destructive){stopConfirmation=true} label:{
                Label("Stop session",systemImage:"stop.circle").frame(maxWidth:.infinity,minHeight:44)
            }.buttonStyle(.borderedProminent).tint(.red)
        }.disabled(recorder.busy)
    }
    private func action(_ label:String,_ handler:@escaping ()->Void)->some View {
        Button(action:handler){Text(label).frame(maxWidth:.infinity,minHeight:42)}.buttonStyle(.bordered)
    }
    private var sessions: some View {
        VStack(alignment:.leading,spacing:12) {
            Text("Saved sessions").font(.title2.bold())
            if recorder.files.isEmpty{Text("No recordings yet").foregroundColor(.secondary)}
            ForEach(recorder.files,id:\.self){file in
                VStack(alignment:.leading,spacing:6) {
                    if let date=try? file.resourceValues(forKeys:[.contentModificationDateKey]).contentModificationDate{
                        Text(date,style:.date).font(.headline)
                        Text(date,style:.time).font(.subheadline)
                    }
                    Text(file.deletingPathExtension().lastPathComponent.prefix(8)).font(.caption.monospaced()).foregroundColor(.secondary)
                    HStack {
                        Button {recorder.export(file)} label:{Label("Export ZIP",systemImage:"square.and.arrow.up")}
                            .buttonStyle(.bordered)
                        Spacer()
                        Button(role:.destructive){toDelete=file} label:{Label("Delete",systemImage:"trash")}.buttonStyle(.borderless)
                    }
                }.padding(12).frame(maxWidth:.infinity,alignment:.leading)
                    .background(Color(uiColor:.secondarySystemGroupedBackground)).cornerRadius(10)
            }
        }.disabled(locked)
    }
}
