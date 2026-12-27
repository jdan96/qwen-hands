// The banner opened up: a question of the AI with its choices, its answer, or
// a line for the user to tell it something. `view` is what the server writes
// (see qh_talk.py):
//   id   kind: ask | answer | tell   text   note: a small line under it
//   choices: [words, ...], the first is what the AI would take
//   wait: seconds after which it takes that one; 0 waits for the user
//   reply: the answer has a line to write back
// `heard` tells what the user did. All text is shown as it is, never as
// markup: it comes from the AI, and that may have it from anywhere.
import QtQuick
import QtQuick.Shapes

Item {
    id: card
    property var view: ({})
    property real most: 700          // as tall as it may get
    property bool typing: false      // it has the keyboard
    property var hear: null          // what they are saying: see Hear.qml
    readonly property bool hearing: !!hear
    signal heard(var what)
    signal keyboard(bool wanted)     // it wants it, or gives it back
    property double since: 0         // when it came up, or came back

    readonly property string kind: view.kind || ""
    readonly property var choices: view.choices || []
    readonly property bool ask: kind === "ask"
    readonly property bool answer: kind === "answer"
    readonly property bool tell: kind === "tell"
    readonly property color accent: tell ? "#c9cdd0" : "#3ddc84"
    readonly property color quiet: "#8b9094"
    readonly property color clear: "#f6f7f7"
    property bool open: false        // "Something else…" is a field now
    property int at: 0               // the choice that Enter takes
    property real secs: 0            // seconds until it goes on by itself
    property bool sent: false
    readonly property bool writes: hearing || tell || answer && view.reply === true || ask && (open || !choices.length)
    readonly property real shown: body.height   // while it opens
    width: 466
    height: Math.max(40, column.height)
    FontLoader { id: face; source: "font/Outfit-Regular.ttf" }
    FontLoader { source: "font/Outfit-Light.ttf" }

    onViewChanged: {
        if (!view.id || view.id === last.id) return;
        last.id = view.id; since = Date.now();
        open = false; at = 0; sent = false; field.text = ""; page.contentY = 0;
        secs = view.wait || 0;
    }
    onTypingChanged: if (typing) take()
    QtObject { id: last; property int id: -1 }

    onVisibleChanged: body.out = visible
    function take() { (writes ? field : keys).forceActiveFocus(); }
    function say(what) {
        if (sent) return;
        sent = what.close !== true;
        what.card = view.id;
        heard(what);
    }
    function pick(i) {
        if (i < choices.length) say({pick: i});
        else { open = true; keyboard(true); take(); }
    }

    Timer {   // somebody who types, or moves the mouse here, is about to answer
        interval: 100; repeat: true
        running: card.ask && card.secs > 0 && !card.sent && !card.typing && !card.hearing
        onTriggered: {
            if (over.hovered && Date.now() - over.moved < 4000) return;
            card.secs = Math.max(0, card.secs - 0.1);
            if (card.secs === 0) card.say({late: true});
        }
    }
    HoverHandler {   // a pointer that lay here when the card came up is no sign
        id: over
        property double moved: 0
        property point from
        onHoveredChanged: { from = point.position; moved = 0; }
        onPointChanged: if (Math.abs(point.position.x - from.x) + Math.abs(point.position.y - from.y) > 4) { from = point.position; moved = Date.now(); }
    }

    Item {   // the keys, while no field has them
        id: keys
        Keys.onPressed: e => {
            const n = card.choices.length;
            if (e.key === Qt.Key_Escape && card.answer) card.say({close: true});
            else if (e.key === Qt.Key_Escape) card.keyboard(false);
            else if (!card.ask) return;
            else if (e.key === Qt.Key_Down || e.key === Qt.Key_Tab) card.at = (card.at + 1) % (n + 1);
            else if (e.key === Qt.Key_Up || e.key === Qt.Key_Backtab) card.at = (card.at + n) % (n + 1);
            else if (e.key === Qt.Key_Return || e.key === Qt.Key_Enter) card.pick(card.at);
            else if (e.text >= "1" && e.text <= "9" && +e.text <= n + 1) card.pick(+e.text - 1);
            else if (e.text >= " ") { card.open = true; card.take(); field.insert(field.length, e.text); }
            else return;
            e.accepted = true;
        }
    }

    Rectangle {
        id: body
        property bool out: false     // from the banner's size to its own
        width: parent.width
        height: out ? card.height : 40
        Behavior on height { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
        radius: 20
        color: "#0d0f10"
        border { width: 1; color: "#1fffffff" }
        clip: true

        Shape {
            x: 20; y: 15.5; width: 14; height: 14
            visible: !card.tell
            preferredRendererType: Shape.CurveRenderer
            ShapePath { strokeWidth: -1; fillColor: card.accent; PathSvg { path: "M1.5 0.8L12.6 6.1L7.8 7.7L5.9 12.4Z" } }
        }
        Row {
            x: 21.5; y: 14.5; spacing: 4; visible: card.tell
            Repeater { model: 2; Rectangle { width: 3; height: 11; radius: 1.5; color: card.accent } }
        }

        Column {
            id: column
            width: parent.width
            Item { width: 1; height: 11 }
            Item {   // what it says
                x: 44; width: parent.width - 44 - (card.answer ? 46 : 24)
                height: Math.min(words.implicitHeight, Math.max(60, card.most - (card.writes ? 100 : 50)))
                Flickable {
                    id: page
                    anchors.fill: parent
                    contentHeight: words.implicitHeight; clip: true
                    interactive: contentHeight > height
                    boundsBehavior: Flickable.StopAtBounds
                    TextEdit {
                        id: words
                        width: page.width
                        text: card.view.text || ""; textFormat: TextEdit.PlainText
                        wrapMode: TextEdit.Wrap; readOnly: true
                        selectByMouse: card.answer; persistentSelection: true
                        color: card.clear; selectionColor: "#553ddc84"; selectedTextColor: card.clear
                        font { family: face.name; pixelSize: card.answer ? 15 : 16; letterSpacing: 0.1 }
                    }
                }
                Rectangle {   // there is more
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: 36; opacity: page.atYEnd || !page.interactive ? 0 : 1
                    gradient: Gradient { GradientStop { position: 0; color: "#000d0f10" } GradientStop { position: 1; color: "#0d0f10" } }
                    Behavior on opacity { NumberAnimation { duration: 120 } }
                }
            }
            Text {
                x: 44; topPadding: 7
                visible: text !== ""
                text: card.view.note || ""; textFormat: Text.PlainText
                color: card.quiet
                font { family: face.name; pixelSize: 11; letterSpacing: 0.1 }
            }
            Item { width: 1; height: card.ask || card.writes ? 10 : 13 }

            Repeater {   // the choices, and a last one for none of them
                model: card.ask && card.choices.length ? card.choices.length + 1 : 0
                Rectangle {
                    id: choice
                    required property int index
                    readonly property bool other: index === card.choices.length
                    readonly property bool lit: touch.containsMouse || card.typing && !card.open && card.at === index
                    x: 9; width: card.width - 18; radius: 11
                    height: other && (card.open || card.hearing) ? 0 : Math.max(36, label.implicitHeight + 16)
                    visible: height > 0
                    color: touch.pressed ? "#22ffffff" : lit ? "#14ffffff" : "transparent"
                    Behavior on color { ColorAnimation { duration: 90 } }
                    Rectangle {
                        x: 9.5; width: 18; height: 18; radius: 6
                        anchors.verticalCenter: parent.verticalCenter
                        color: choice.index === 0 ? "#263ddc84" : "#12ffffff"
                        Text {
                            anchors.centerIn: parent
                            text: choice.index + 1
                            color: choice.index === 0 ? card.accent : card.quiet
                            font { family: face.name; pixelSize: 11 }
                        }
                    }
                    Text {
                        id: label
                        x: 35; width: parent.width - 47
                        anchors.verticalCenter: parent.verticalCenter
                        text: choice.other ? "Something else…" : card.choices[choice.index]
                        textFormat: Text.PlainText; wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight
                        color: choice.other ? card.quiet : card.clear
                        font { family: face.name; pixelSize: 15; letterSpacing: 0.1 }
                    }
                    MouseArea {
                        id: touch
                        anchors.fill: parent; hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        // one that was on its way to something else is no answer
                        onClicked: if (Date.now() - card.since > 500) card.pick(choice.index)
                    }
                }
            }

            Rectangle {   // what the user writes
                visible: card.writes
                x: 12; width: card.width - 24
                height: Math.min(field.implicitHeight, 96) + 18; radius: 13
                color: "#12ffffff"
                border { width: 1; color: card.typing && field.activeFocus ? "#803ddc84" : "#17ffffff" }
                Behavior on border.color { ColorAnimation { duration: 120 } }
                Hear {
                    x: 8; width: parent.width - 20
                    anchors.verticalCenter: parent.verticalCenter
                    visible: card.hearing
                    hear: card.hear; family: face.name
                }
                Flickable {
                    id: lines
                    visible: !card.hearing
                    anchors { fill: parent; leftMargin: 32; rightMargin: 40; topMargin: 9; bottomMargin: 9 }
                    contentHeight: field.implicitHeight; clip: true
                    contentY: Math.max(0, contentHeight - height)
                    TextEdit {
                        id: field
                        width: lines.width
                        textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                        color: card.clear; selectionColor: "#553ddc84"; selectedTextColor: card.clear
                        selectByMouse: true
                        cursorVisible: card.typing && activeFocus
                        font { family: face.name; pixelSize: 15; letterSpacing: 0.1 }
                        Keys.onPressed: e => {
                            if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && !(e.modifiers & Qt.ShiftModifier)) {
                                if (text.trim() !== "") card.say({text: text.trim()});
                            } else if (e.key === Qt.Key_Escape) {
                                if (card.ask && card.choices.length) { card.open = false; text = ""; card.take(); }
                                else if (card.tell || text === "") card.say({close: true});
                                else card.keyboard(false);
                            } else return;
                            e.accepted = true;
                        }
                    }
                }
                Text {
                    x: 32; anchors.verticalCenter: parent.verticalCenter
                    visible: field.text === "" && field.preeditText === "" && !card.hearing
                    text: card.tell ? "Tell the AI something…" : card.answer ? "Reply…" : "Your answer…"
                    color: "#767b7f"
                    font { family: face.name; pixelSize: 15; weight: Font.Light; letterSpacing: 0.1 }
                }
                MouseArea {   // the first click brings the keyboard here
                    anchors.fill: parent
                    enabled: !(card.typing && field.activeFocus) && !card.hearing
                    cursorShape: Qt.IBeamCursor
                    onClicked: { card.keyboard(true); field.forceActiveFocus(); }
                }
                Rectangle {   // send
                    anchors { right: parent.right; rightMargin: 7; bottom: parent.bottom; bottomMargin: 6 }
                    width: 26; height: 26; radius: 9
                    opacity: field.text.trim() === "" || card.hearing ? 0 : 1
                    color: send.containsMouse ? "#403ddc84" : "#263ddc84"
                    Behavior on opacity { NumberAnimation { duration: 120 } }
                    Shape {
                        anchors.centerIn: parent; width: 12; height: 12
                        preferredRendererType: Shape.CurveRenderer
                        ShapePath { strokeColor: "#3ddc84"; strokeWidth: 1.8; fillColor: "transparent"; capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
                            PathSvg { path: "M6 11V1.5M2 5.5L6 1.5L10 5.5" } }
                    }
                    MouseArea { id: send; anchors.fill: parent; hoverEnabled: true; enabled: parent.opacity > 0; cursorShape: Qt.PointingHandCursor; onClicked: card.say({text: field.text.trim()}) }
                }
            }

            Item {   // how to answer with the keyboard, and when it goes on
                visible: card.ask || card.tell
                width: parent.width; height: 30
                Text {
                    x: 44; anchors.verticalCenter: parent.verticalCenter
                    text: card.hearing ? "Esc calls it off"
                        : card.tell ? "Enter sends it, Esc goes on as planned"
                        : card.open || !card.choices.length ? card.typing ? "Enter sends it" : "Ctrl twice to type here"
                        : card.typing ? "a number or ↑ ↓ and Enter" : "Ctrl twice to answer by keyboard"
                    color: card.quiet
                    font { family: face.name; pixelSize: 11; letterSpacing: 0.1 }
                }
                Text {
                    anchors { right: parent.right; rightMargin: 22; verticalCenter: parent.verticalCenter }
                    visible: card.secs > 0
                    text: "goes on with 1 in " + Math.ceil(card.secs) + " s"
                    color: card.quiet
                    font { family: face.name; pixelSize: 11; letterSpacing: 0.1 }
                }
            }
            Item { width: 1; height: card.answer && card.writes ? 12 : card.ask || card.tell ? 4 : 0 }
        }

        Rectangle {   // the time that is left
            x: 20; anchors.bottom: parent.bottom
            height: 1.5; radius: 0.75; color: card.accent
            visible: card.secs > 0
            width: (card.width - 40) * card.secs / Math.max(1, card.view.wait || 1)
            Behavior on width { NumberAnimation { duration: 100 } }
        }

        Item {   // close
            visible: card.answer
            x: parent.width - 38; y: 9; width: 26; height: 26
            Rectangle { anchors.fill: parent; radius: 9; color: shut.containsMouse ? "#1cffffff" : "transparent" }
            Shape {
                anchors.centerIn: parent; width: 10; height: 10
                preferredRendererType: Shape.CurveRenderer
                ShapePath { strokeColor: shut.containsMouse ? card.clear : card.quiet; strokeWidth: 1.4; fillColor: "transparent"; capStyle: ShapePath.RoundCap
                    PathSvg { path: "M1 1L9 9M9 1L1 9" } }
            }
            MouseArea { id: shut; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: card.say({close: true}) }
        }
    }
}
