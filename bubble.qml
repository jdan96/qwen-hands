// The "hands off" banner. qwen-hands starts it while the AI drives and writes
// the state file it reads:
//   line 1: a counter (no change for 4 s = the server died: quit)
//   line 2: the last key or click, line 3: how often one was sent (the Mac's)
//   line 4: acting | waiting | paused | going | offer | stopped | done | idle
//           | gone
//   line 5: why it stopped or waits ("you moved the mouse")
//   line 6: JSON for Banner.qml, in `card` for Card.qml, in `sight` for
//   Sight.qml and in `hear` what the user is saying (Hear.qml); `stay`: leave
//   after this many ms, `alone`: only when the user closes it, whether or not
//   the server is still there; `hide`: not now
// What the user does in it goes to the server as lines of JSON on stderr.
// The banner lets every click through; only the button beside "Paused" and an
// open card take them. The card gets the keyboard when the user clicks into
// its field or presses Ctrl twice, never by itself: that would close the menu
// they have open. `keys` says so: a new number above 0 gives it the keyboard,
// one below 0 takes it away (the user is elsewhere).
import QtQml
import QtQuick
import QtQuick.Window
import org.kde.layershell as LayerShell

QtObject {
    id: app
    property string stateFile: Qt.application.arguments[Qt.application.arguments.length - 1]
    readonly property real size: parseFloat(Qt.application.arguments[Qt.application.arguments.length - 3]) || Math.min(1.35, Math.max(1, top.screen.height / 1080))
    readonly property int under: parseInt(Qt.application.arguments[Qt.application.arguments.length - 2]) || 0  // a bar's height
    readonly property string on: Qt.application.arguments[Qt.application.arguments.length - 4]  // the AI's screen; "": any
    readonly property var home: Qt.application.screens.find(s => s.name === on) || Qt.application.screens[0]
    // a screen came, went or moved: quit, and the server starts it on the right one
    readonly property string layout: Array.from(Qt.application.screens).map(s => s ? [s.name, s.virtualX, s.virtualY].join() : "").join(";")
    property string had: ""
    onLayoutChanged: if (had === "") had = layout; else if (layout !== had && !orphan) Qt.quit()
    property bool show: false      // the target mark too
    property string beat: ""
    property double heard: Date.now()
    property string json: ""
    property bool alone: false
    property bool orphan: false    // the server has ended, the answer stays
    property bool hide: false
    property int keys: 0
    property bool typing: false    // the user wants the keyboard in the card
    onTypingChanged: Qt.callLater(sheet.update)   // it counts from the next frame on

    function go() { banner.away = true; bye.start(); }
    function tell(what) { console.warn("qh " + JSON.stringify(what)); }
    function poll() {
        const x = new XMLHttpRequest();
        x.onreadystatechange = function() {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            const l = (x.responseText || "").split("\n");
            if (l.length < 5 || l[0] === app.beat) {
                const over = app.beat === "" || Date.now() - app.heard > 4000;
                if (over && app.alone) app.orphan = true;
                else if (over) Qt.quit();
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
                app.alone = v.alone === true;
                app.hide = v.hide === true;
                if (!v.stay) last.stop();
                else if (!last.running) { last.interval = v.stay; last.restart(); }
                if (v.sight) {
                    app.show = true;
                    if (v.sight.n !== lock.sight.n) lock.sight = v.sight;
                }
                if (!v.card || v.card.id !== card.view.id || app.hide) app.typing = false;
                if (v.card && JSON.stringify(v.card) !== JSON.stringify(card.view)) card.view = v.card;
                card.hear = v.hear || null;
                app.open = !!v.card;
                if ((v.keys || 0) !== app.keys) { app.keys = v.keys || 0; app.typing = app.open && app.keys > 0; }
            }
        };
        x.open("GET", "file://" + app.stateFile);
        x.send();
    }
    property bool open: false      // there is a card
    property Timer poller: Timer {
        interval: app.show ? 16 : app.alone ? 100 : 33; running: !app.orphan; repeat: true; triggeredOnStart: true
        onTriggered: app.poll()
    }
    property Timer last: Timer { onTriggered: app.go() }
    property Timer bye: Timer { interval: 220; onTriggered: Qt.quit() }

    property Window top: Window {
        screen: app.home; x: app.home.virtualX; y: app.home.virtualY  // without a place Qt picks another
        visible: true              // always: with its last window Qt would end
        color: "transparent"
        width: 500 * app.size; height: Math.max(60, sheet.visible ? card.height + 24 : 0) * app.size
        flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus
        LayerShell.Window.scope: "qwen-hands"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop
        LayerShell.Window.margins.top: app.under
        LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1
        Banner { id: banner; visible: !app.hide; scale: app.size; transformOrigin: Item.TopLeft; knob: mode === "offer" && !hearing ? 70 : 0; card: sheet.visible ? card.shown : 0 }
    }
    property Window knob: Window {   // "Go on", over the right end of the banner
        screen: app.home; x: app.home.virtualX; y: app.home.virtualY
        visible: banner.mode === "offer" && !banner.away && !banner.hearing && !app.open && !app.hide
        onVisibleChanged: if (visible) press.since = Date.now()
        color: "transparent"
        width: 64 * app.size; height: 28 * app.size
        flags: Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        LayerShell.Window.scope: "qwen-hands-button"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop | LayerShell.Window.AnchorLeft
        LayerShell.Window.margins.top: app.under + 12 * app.size
        LayerShell.Window.margins.left: Screen.width / 2 + 163 * app.size
        LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1
        Rectangle {
            anchors.fill: parent; radius: height / 2
            color: press.pressed ? "#ffffff" : press.containsMouse ? "#5be69b" : "#3ddc84"
            Behavior on color { ColorAnimation { duration: 90 } }
            Text {
                anchors.centerIn: parent
                text: "Go on"; color: "#0d0f10"
                font { family: face.name; pixelSize: 13 * app.size }
            }
            MouseArea {   // not a click that was on its way to something else
                id: press
                property double since: 0
                anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                onPressed: if (Date.now() - since > 400) app.tell({go: true})
            }
        }
        FontLoader { id: face; source: "font/Outfit-Regular.ttf" }
    }
    property Window sheet: Window {   // the card, exactly its size
        screen: app.home; x: app.home.virtualX; y: app.home.virtualY
        visible: app.open && !banner.away && !app.hide
        color: "transparent"
        width: 466 * app.size; height: Math.max(40, Math.ceil(card.height)) * app.size
        flags: Qt.FramelessWindowHint
        LayerShell.Window.scope: "qwen-hands-card"
        LayerShell.Window.layer: LayerShell.Window.LayerOverlay
        LayerShell.Window.anchors: LayerShell.Window.AnchorTop
        LayerShell.Window.margins.top: app.under + 6 * app.size
        LayerShell.Window.keyboardInteractivity: app.typing ? LayerShell.Window.KeyboardInteractivityExclusive : LayerShell.Window.KeyboardInteractivityNone
        LayerShell.Window.exclusionZone: -1
        onHeightChanged: if (app.open) app.tell({tall: height})
        onVisibleChanged: if (visible) { card.since = Date.now(); app.tell({tall: height}); } else off.restart()
        onActiveChanged: app.tell({typing: active && app.typing})
        Card {
            id: card
            visible: app.open
            scale: app.size; transformOrigin: Item.TopLeft
            most: Screen.height * 0.6 / app.size
            typing: app.typing && Window.active
            onKeyboard: wanted => app.typing = wanted
            onHeard: what => { app.tell(what); if (app.orphan) app.go(); }
        }
        Item {   // above all of it: every press here is for the card
            anchors.fill: parent
            PointHandler { acceptedButtons: Qt.AllButtons; onActiveChanged: if (active) app.tell({pressed: true}) }
        }
    }
    property Timer off: Timer { interval: 20; onTriggered: app.tell({tall: 0}) }   // nothing takes a click there now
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
