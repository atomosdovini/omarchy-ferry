import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Ferry: the state of your ticket pipeline in the Omarchy bar.
//
//   ▸ 2   running      ◆ 1   needs your answer      ✓ 1   ready for review      ▲ 1   stalled or failed
//
// Click opens the dashboard in your terminal (or the first-run setup if Ferry isn't configured yet).
// Middle/right click refreshes now. Hover lists the tickets.
//
//   omarchy bar set io.github.atomosdovini.ferry interval 10     # seconds between checks (3-300)
BarWidget {
  id: root
  moduleName: "io.github.atomosdovini.ferry"

  // The plugin folder, resolved from this file. A path that could break out of shell quoting is refused.
  readonly property string dir: Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "").replace(/\/$/, "")
  readonly property bool safeDir: dir.length > 0 && dir.indexOf("'") < 0
  readonly property int interval: Math.max(3, Math.min(300, Number(setting("interval", 10)) || 10))

  property bool configured: true
  property bool failed: false
  property var counts: ({ running: 0, needs_input: 0, ready: 0, problem: 0 })
  property var tickets: []

  readonly property int total: counts.running + counts.needs_input + counts.ready + counts.problem
  readonly property color okColor: "#6fbf73"

  function label(t) {
    var mark = { running: "▸", needs_input: "◆", ready: "✓", problem: "▲" }[t.group] || "·"
    var line = mark + " " + t.key + "  " + String(t.state).replace(/_/g, " ").toLowerCase()
    if (t.summary) line += "  —  " + String(t.summary).replace(/[<>&]/g, " ").slice(0, 60)
    return line
  }

  function details() {
    if (!safeDir) return "Ferry: the plugin folder path has an unsupported character"
    if (failed) return "Ferry: can't read status (is python3 installed?)"
    if (!configured) return "Ferry isn't configured yet.\nClick to run the setup."
    if (tickets.length === 0) return "No tickets in flight.\nClick to open the dashboard."
    var lines = []
    for (var i = 0; i < tickets.length && i < 12; i++) lines.push(label(tickets[i]))
    lines.push("\nClick: dashboard · Middle click: refresh")
    return lines.join("\n")
  }

  property double lastOpen: 0

  // One dashboard only: focus the open window instead of starting another.
  // The time check stops a fast double click before the window exists.
  function open() {
    if (!safeDir || !root.bar) return
    var now = Date.now()
    if (now - lastOpen < 1500) return
    lastOpen = now
    var ferry = "'" + dir + "/ferry'"
    root.bar.run("omarchy-launch-or-focus-tui --app-id=io.github.atomosdovini.ferry " + ferry + (configured ? " tui" : " setup"))
  }

  function refresh() {
    if (!safeDir) return
    if (status.running) return
    status.running = true
  }

  Process {
    id: status
    command: ["sh", "-c", "exec \"$1\" status --json", "sh", root.dir + "/ferry"]
    stdout: StdioCollector {
      id: output
      waitForEnd: true
    }
    onExited: function(exitCode) {
      var reply = null
      try { reply = JSON.parse(output.text) } catch (e) {}
      if (exitCode === 0 && reply && reply.counts) {
        root.failed = false
        root.configured = reply.configured !== false
        root.counts = reply.counts
        root.tickets = reply.tickets || []
      } else {
        root.failed = true
      }
    }
  }

  Timer {
    interval: root.interval * 1000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    labelVisible: root.vertical
    text: root.configured ? String(root.total) : "!"
    fixedWidth: root.vertical ? -1 : Math.ceil(row.implicitWidth + root.scaledMargin * 2)
    fontSize: root.vertical ? Style.font.caption : Style.font.body
    dimmed: root.failed || (root.configured && root.total === 0)
    tooltipText: root.details()
    onPressed: function(b) {
      if (b === Qt.MiddleButton || b === Qt.RightButton) root.refresh()
      else root.open()
    }
  }

  readonly property real scaledMargin: Style.spaceReal(button.horizontalMargin)

  Row {
    id: row
    visible: !root.vertical
    anchors.centerIn: parent
    spacing: Style.spaceReal(8)
    opacity: root.failed ? 0.45 : 1

    Text {
      text: root.configured ? "ferry" : "ferry · set up"
      color: root.bar ? root.bar.barForeground : Commons.Color.foreground
      opacity: root.configured && root.total > 0 ? 0.6 : 0.45
      font.family: root.bar ? root.bar.fontFamily : Style.font.family
      font.pixelSize: Style.font.caption
      renderType: Text.NativeRendering
      anchors.verticalCenter: parent.verticalCenter
    }
    Repeater {
      model: root.configured ? [
        { mark: "▸", n: root.counts.running, tone: "run" },
        { mark: "◆", n: root.counts.needs_input, tone: "ask" },
        { mark: "✓", n: root.counts.ready, tone: "ok" },
        { mark: "▲", n: root.counts.problem, tone: "bad" }
      ] : []
      Text {
        visible: modelData.n > 0
        text: modelData.mark + " " + modelData.n
        color: modelData.tone === "ok" ? root.okColor
          : (modelData.tone === "ask" || modelData.tone === "bad") ? Commons.Color.urgent
          : (root.bar ? root.bar.barForeground : Commons.Color.foreground)
        font.family: root.bar ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.body
        font.bold: modelData.tone !== "run"
        renderType: Text.NativeRendering
        anchors.verticalCenter: parent.verticalCenter
      }
    }
  }
}
