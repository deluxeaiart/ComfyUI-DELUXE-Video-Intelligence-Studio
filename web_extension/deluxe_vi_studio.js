// Puts the Video Intelligence Studio page inside the node.
import { app } from "../../scripts/app.js";

const NODE = "DeluxeVIStudio";
const W = 1180, H = 980;

function fit(node) {
  const host = node.__viHost;
  if (!host) return;
  host.style.width = `${Math.max(400, Math.round((node.size?.[0] || W) - 24))}px`;
  host.style.height = `${Math.max(400, Math.round((node.size?.[1] || H) - 58))}px`;
}

app.registerExtension({
  name: "deluxe.videointelligence.studio",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE) return;
    const wrap = (name, fn) => {
      const old = nodeType.prototype[name];
      nodeType.prototype[name] = function (...args) {
        const r = old?.apply(this, args);
        fn.apply(this, args);
        return r;
      };
    };
    wrap("onNodeCreated", function () {
      this.color = "#241331";
      this.bgcolor = "#0e0a16";
      const host = document.createElement("div");
      host.style.cssText = "box-sizing:border-box;overflow:hidden;border-radius:10px;border:1px solid #673481;background:#0f0d14;margin:0;padding:0;";
      const frame = document.createElement("iframe");
      frame.title = "DELUXE Video Intelligence Studio";
      frame.setAttribute("allow", "clipboard-read; clipboard-write; fullscreen");
      frame.style.cssText = "display:block;width:100%;height:100%;border:0;background:#0f0d14;";
      frame.src = "/deluxe_vi_studio/";
      host.append(frame);
      this.__viHost = host;
      this.__viFrame = frame;
      const w = this.addDOMWidget("studio", "deluxe_vi_studio", host, {
        serialize: false, hideOnZoom: false, margin: 8,
        getMinHeight: () => 560, getMaxHeight: () => 6000,
        getHeight: () => Math.max(400, (this.size?.[1] || H) - 58),
      });
      w.serialize = false;
      w.computeSize = () => [Math.max(400, (this.size?.[0] || W) - 24), Math.max(400, (this.size?.[1] || H) - 58)];
      if (!this.properties?.vi_sized) {
        this.setSize([W, H]);
        this.properties = this.properties || {};
        this.properties.vi_sized = true;
      }
      fit(this);
    });
    wrap("onResize", function () { fit(this); });
    wrap("onConfigure", function () { fit(this); });
    wrap("onRemoved", function () {
      if (this.__viFrame) this.__viFrame.src = "about:blank";
      this.__viHost?.remove();
      this.__viHost = this.__viFrame = null;
    });
  },
});
