// The "hands off" popup for desktops without the Noctalia one. qwen-hands
// starts it while the AI drives and writes the state file it reads:
//   line 1: a counter (no change for 5 s = the server died: quit)
//   line 2: the last key or click
//   line 3: how often one was sent
//   line 4: acting | waiting | stopped
//   line 5: why it stopped ("you moved the mouse")
// It never takes focus or clicks.
import QtQml
import QtQuick
import QtQuick.Window
import org.kde.layershell as LayerShell

QtObject {
    id: app
    property string stateFile: Qt.application.arguments[Qt.application.arguments.length - 1]
    property string beat: ""
    property int stale: 0
    property string serial: ""
    property string label: ""       // last key or click
    property int shown: 0           // bumps when a new label arrives
    property string mode: "acting"  // acting | waiting | stopped
    property string why: ""        // why it stopped
    property bool full: true        // the how-to-stop hint is showing

    function poll() {
        const x = new XMLHttpRequest();
        x.onreadystatechange = function() {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            const l = (x.responseText || "").split("\n");
            if (l.length < 3 || l[0] === app.beat) {
                if (++app.stale > 50) Qt.quit();
                if (l.length < 3) return;
            } else app.stale = 0;
            app.beat = l[0];
            const m = l.length > 3 && l[3] ? l[3] : "acting";
            if (m !== app.mode) {
                app.mode = m;
                if (m === "stopped") { app.full = true; hint.restart(); }
            }
            app.why = l.length > 4 ? l[4] : "";
            if (l[2] !== app.serial) {
                app.serial = l[2];
                app.label = l[1];
                app.shown += 1;
            }
        };
        x.open("GET", "file://" + app.stateFile);
        x.send();
    }

    property Timer poller: Timer {
        interval: 100; running: true; repeat: true; triggeredOnStart: true
        onTriggered: app.poll()
    }
    // the hint is needed the first times only: after 8 s the pill shrinks
    property Timer hint: Timer { interval: 8000; running: true; onTriggered: app.full = false }

    property Window pill: Window {
        id: win
        visible: true
        color: "transparent"
        width: 900
        height: 60
        flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        LayerShell.Window.scope: "qwen-hands"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop
        LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1

        readonly property bool stopped: app.mode === "stopped"
        readonly property color accent: stopped ? "#e8ece9" : "#2ecc71"

        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            y: 8
            height: 44
            width: row.width + 36
            radius: 22
            color: "#f20d1a12"
            border { color: win.accent; width: 2 }
            Row {
                id: row
                anchors.centerIn: parent
                spacing: 12
                // state by shape, not only by colour: a full dot acts,
                // a ring waits, a square is stopped
                Rectangle {
                    id: dot
                    width: 10; height: 10
                    radius: win.stopped ? 2 : 5
                    color: app.mode === "waiting" ? "transparent" : win.accent
                    border { color: win.accent; width: 2 }
                    anchors.verticalCenter: parent.verticalCenter
                    SequentialAnimation on opacity {
                        running: app.mode === "acting"
                        loops: Animation.Infinite
                        alwaysRunToEnd: true
                        NumberAnimation { to: 0.3; duration: 700 }
                        NumberAnimation { to: 1; duration: 700 }
                    }
                }
                Text {
                    textFormat: Text.PlainText
                    text: win.stopped ? "Stopped: " + (app.why || "you took over")
                        : app.mode === "waiting" ? "AI is thinking and may go on"
                        : "AI is using your mouse and keyboard"
                    color: "white"
                    font { pixelSize: 16; bold: true }
                    anchors.verticalCenter: parent.verticalCenter
                }
                Rectangle {
                    id: cap
                    visible: !win.stopped && key.text !== "" && opacity > 0
                    height: 26; width: key.width + 18; radius: 6; color: "#2ecc71"
                    anchors.verticalCenter: parent.verticalCenter
                    Text {
                        id: key
                        text: app.label
                        textFormat: Text.PlainText  // it comes from the AI
                        anchors.centerIn: parent
                        color: "#0d1a12"
                        font { pixelSize: 14; bold: true }
                    }
                    SequentialAnimation {
                        id: fade
                        PropertyAction { target: cap; property: "opacity"; value: 1 }
                        PauseAnimation { duration: 1200 }
                        NumberAnimation { target: cap; property: "opacity"; to: 0; duration: 300 }
                    }
                    Connections {
                        target: app
                        function onShownChanged() { if (app.label) fade.restart(); }
                    }
                }
                Text {
                    visible: app.full
                    text: win.stopped ? "Press Enter in the AI app to let it go on"
                                      : "Move the mouse or press Esc twice to stop"
                    color: "#b8c7bd"
                    font.pixelSize: 13
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
    }
}
