"use strict";
new QWebChannel(qt.webChannelTransport, channel => {
  document.querySelector("[role=status]").textContent = "Desktop shell ready";
  channel.objects.shell.ready();
});
