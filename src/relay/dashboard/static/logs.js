// Follows the log tail: appends each line the stream sends, and says how the tail stands
// when that changes. Every value is put on the page as text, never as markup.
(function () {
  "use strict";
  var tail = document.getElementById("tail");
  if (!tail || !tail.dataset.stream || !window.EventSource) { return; }
  var lines = tail.firstElementChild;
  var live = document.getElementById("live");
  var source = new EventSource(tail.dataset.stream);
  source.addEventListener("line", function (message) {
    lines.appendChild(document.createTextNode(JSON.parse(message.data).text + "\n"));
  });
  source.addEventListener("tail", function (message) {
    var said = JSON.parse(message.data);
    if (!live) { return; }
    if (said.state === "off") {
      live.textContent = "The tail is off: nothing more is shown. What is above was shown while it was on.";
    } else if (said.state === "unreadable") {
      live.textContent = "The tail cannot be read just now: " + said.why;
    } else if (said.replaced) {
      live.textContent = "The tail's session or its lines changed: part of it is not shown, and what follows is what there is now (session " + said.session.revision + ", " + said.session.level + ").";
    } else {
      live.textContent = "Following the tail (session " + said.session.revision + ", " + said.session.level + ").";
    }
  });
  source.onerror = function () { if (live) { live.textContent = "Reconnecting to the tail."; } };
}());
