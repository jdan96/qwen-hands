// The "hands off" popup for desktops without the Noctalia one. qwen-hands
// starts it while the AI drives and writes the state file it reads:
//   line 1: a counter (no change for 5 s = the server died: quit)
//   line 2: the last key or click, line 3: how often one was sent
// It never takes focus or clicks.
import QtQuick
import QtQuick.Window
import org.kde.layershell as LayerShell

Window {
    id: win
    property string stateFile: Qt.application.arguments[Qt.application.arguments.length - 1]
    property string beat: ""
    property int stale: 0
    property string serial: ""
    visible: true
    color: "transparent"
    width: 760
    height: 60
    flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
    LayerShell.Window.scope: "qwen-hands"
    LayerShell.Window.layer: LayerShell.Window.LayerOverlay
    LayerShell.Window.anchors: LayerShell.Window.AnchorTop
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
    LayerShell.Window.exclusionZone: -1

    function poll() {
        const x = new XMLHttpRequest();
        x.onreadystatechange = function() {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            const l = (x.responseText || "").split("\n");
            if (l.length < 3 || l[0] === beat) {
                if (++stale > 50) Qt.quit();
                if (l.length < 3) return;
            } else stale = 0;
            beat = l[0];
            if (l[2] !== serial) {
                serial = l[2];
                key.text = l[1];
                if (l[1]) fade.restart();
            }
        };
        x.open("GET", "file://" + stateFile);
        x.send();
    }
    Timer { interval: 100; running: true; repeat: true; triggeredOnStart: true; onTriggered: win.poll() }

    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        y: 8
        height: 44
        width: row.width + 36
        radius: 22
        color: "#f20d1a12"
        border { color: "#2ecc71"; width: 2 }
        Row {
            id: row
            anchors.centerIn: parent
            spacing: 12
            Rectangle {
                width: 10; height: 10; radius: 5; color: "#2ecc71"
                anchors.verticalCenter: parent.verticalCenter
                SequentialAnimation on opacity {
                    loops: Animation.Infinite
                    NumberAnimation { to: 0.3; duration: 700 }
                    NumberAnimation { to: 1; duration: 700 }
                }
            }
            Text {
                text: "AI is using your mouse"; color: "white"
                font { pixelSize: 16; bold: true }
                anchors.verticalCenter: parent.verticalCenter
            }
            Rectangle {
                id: cap
                visible: key.text !== "" && opacity > 0
                height: 26; width: key.width + 18; radius: 6; color: "#2ecc71"
                anchors.verticalCenter: parent.verticalCenter
                Text { id: key; anchors.centerIn: parent; color: "#0d1a12"; font { pixelSize: 14; bold: true } }
                SequentialAnimation {
                    id: fade
                    PropertyAction { target: cap; property: "opacity"; value: 1 }
                    PauseAnimation { duration: 1200 }
                    NumberAnimation { target: cap; property: "opacity"; to: 0; duration: 300 }
                }
            }
            Text {
                text: "move the mouse or Esc ×2 to stop"; color: "#b8c7bd"
                font.pixelSize: 13
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
