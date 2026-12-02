// Follows the ledger: appends each event the stream sends, once, in order. Every value
// is put on the page as text, never as markup.
(function () {
  "use strict";
  var table = document.getElementById("ledger");
  if (!table || !table.dataset.stream || !window.EventSource) { return; }
  var body = table.tBodies[0];
  var live = document.getElementById("live");
  // The last sequence on the page, for this project and these filters.
  var applied = Number(table.dataset.through) || 0;
  var rows = body.rows;
  if (rows.length) { applied = Math.max(applied, Number(rows[rows.length - 1].dataset.sequence) || 0); }

  function cell(row, text) {
    var td = document.createElement("td");
    td.textContent = text;
    row.appendChild(td);
    return td;
  }

  function pairs(td, of, none) {
    var names = Object.keys(of);
    if (!names.length) { td.textContent = none; return; }
    names.forEach(function (name) {
      var span = document.createElement("span");
      span.className = "pair";
      span.textContent = name + " " + of[name];
      td.appendChild(span);
      td.appendChild(document.createTextNode(" "));
    });
  }

  var source = new EventSource(table.dataset.stream);
  source.addEventListener("ledger", function (message) {
    var event = JSON.parse(message.data);
    if (!(event.sequence > applied)) { return; }  // seen already: applied once
    var row = document.createElement("tr");
    row.dataset.sequence = String(event.sequence);
    cell(row, String(event.sequence));
    cell(row, event.at);
    cell(row, event.event);
    cell(row, event.subject || "");
    cell(row, event.actor);
    pairs(cell(row, ""), event.concerns, "");
    pairs(cell(row, ""), event.details, "details not shown");
    body.appendChild(row);
    applied = event.sequence;
  });
  source.onerror = function () { if (live) { live.textContent = "Reconnecting to the ledger."; } };
  source.onopen = function () { if (live) { live.textContent = "Showing events as they are recorded."; } };
}());
