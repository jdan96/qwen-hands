// The "hands off" banner. qwen-hands starts it while the AI drives and writes
// the state file it reads:
//   line 1: a counter (no change for 4 s = the server died: quit)
//   line 2: the last key or click, line 3: how often one was sent (the Mac's)
//   line 4: acting | waiting | stopped | done | idle | gone
//   line 5: why it stopped ("you moved the mouse")
//   line 6: JSON for Banner.qml and, in `sight`, for Sight.qml; `stay`: leave
//   after this many ms, whether or not the server is still there
// It never takes focus or clicks.
import QtQml
import QtQuick
import QtQuick.Window
import org.kde.layershell as LayerShell

QtObject {
    id: app
    property string stateFile: Qt.application.arguments[Qt.application.arguments.length - 1]
    readonly property real size: parseFloat(Qt.application.arguments[Qt.application.arguments.length - 3]) || 1
    readonly property int under: parseInt(Qt.application.arguments[Qt.application.arguments.length - 2]) || 0  // a bar's height
    readonly property string on: Qt.application.arguments[Qt.application.arguments.length - 4]  // the AI's screen; "": any
    readonly property var home: Qt.application.screens.find(s => s.name === on) || Qt.application.screens[0]
    // a screen came, went or moved: quit, and the server starts it on the right one
    readonly property string layout: Array.from(Qt.application.screens).map(s => s ? [s.name, s.virtualX, s.virtualY].join() : "").join(";")
    property string had: ""
    onLayoutChanged: if (had === "") had = layout; else if (layout !== had) Qt.quit()
    property bool show: false      // the target mark too
    property string beat: ""
    property double heard: Date.now()
    property string json: ""

    function go() { banner.away = true; bye.start(); }
    function poll() {
        const x = new XMLHttpRequest();
        x.onreadystatechange = function() {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            const l = (x.responseText || "").split("\n");
            if (l.length < 5 || l[0] === app.beat) {
                if (app.beat === "" || Date.now() - app.heard > 4000) Qt.quit();
                return;
            }
            app.beat = l[0];
            app.heard = Date.now();
            if (l[3] === "gone") { app.go(); return; }
            banner.mode = l[3];
            banner.why = l[4];
            if (l.length > 5 && l[5] !== app.json) {
                app.json = l[5];
                let v = {};
                try { v = JSON.parse(l[5]); } catch (e) { return; }
                banner.view = v;
                if (v.stay) { last.interval = v.stay; last.restart(); } else last.stop();
                if (v.sight) {
                    app.show = true;
                    if (v.sight.n !== lock.sight.n) lock.sight = v.sight;
                }
            }
        };
        x.open("GET", "file://" + app.stateFile);
        x.send();
    }
    property Timer poller: Timer {
        interval: app.show ? 16 : 33; running: true; repeat: true; triggeredOnStart: true
        onTriggered: app.poll()
    }
    property Timer last: Timer { onTriggered: app.go() }
    property Timer bye: Timer { interval: 220; onTriggered: Qt.quit() }

    property Window top: Window {
        screen: app.home; x: app.home.virtualX; y: app.home.virtualY  // without a place Qt picks another
        visible: true
        color: "transparent"
        width: 500 * app.size; height: 60 * app.size
        flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        LayerShell.Window.scope: "qwen-hands"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop
        LayerShell.Window.margins.top: app.under
        LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1
        Banner { id: banner; scale: app.size; transformOrigin: Item.TopLeft }
    }
    property Window whole: Window {
        screen: app.home; x: app.home.virtualX; y: app.home.virtualY
        visible: app.show
        color: "transparent"
        flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        LayerShell.Window.scope: "qwen-hands-sight"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop | LayerShell.Window.AnchorBottom | LayerShell.Window.AnchorLeft | LayerShell.Window.AnchorRight
        LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1
        Sight { id: lock; anchors.fill: parent }
    }
}
