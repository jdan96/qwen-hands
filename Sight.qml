// The target mark, for demos (QWEN_HANDS_SHOW=1): a thin outline settles
// around what is clicked next, and a faint one stands on each target after it
// that is already in view. It must be gone before the server takes its next
// picture, so everything ends at `until` (ms since 1970).
//   sight: {n, until, w, h, boxes: [[x, y, w, h], ...]}
import QtQuick

Item {
    id: root
    property var sight: ({})
    property real t: 0        // 0 far, 1 settled
    opacity: 0

    onSightChanged: {
        const left = (sight.until || 0) - Date.now();
        if (left < 60 || Math.abs((sight.w || 0) - width) > 1) { play.stop(); opacity = 0; return; }
        near.duration = left * 0.5; hold.duration = left * 0.25; out.duration = left * 0.25;
        play.restart();
    }
    SequentialAnimation {
        id: play
        ParallelAnimation {
            NumberAnimation { target: root; property: "opacity"; from: 0; to: 1; duration: 80 }
            NumberAnimation { id: near; target: root; property: "t"; from: 0; to: 1; easing.type: Easing.OutCubic }
        }
        PauseAnimation { id: hold }
        NumberAnimation { id: out; target: root; property: "opacity"; to: 0 }
    }

    Repeater {
        model: root.sight.boxes || []
        Rectangle {
            required property int index
            required property var modelData
            readonly property real off: index ? 6 : 7 + 10 * (1 - root.t)
            x: modelData[0] - off; y: modelData[1] - off
            width: modelData[2] + 2 * off; height: modelData[3] + 2 * off
            radius: 9
            color: index ? "transparent" : "#1a3ddc84"
            border { width: index ? 1 : 2; color: "#3ddc84" }
            opacity: index ? 0.4 : 1
        }
    }
}
