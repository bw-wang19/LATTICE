import { Check, ChevronDown, X } from "lucide-react";
import { useRef, useState, type CSSProperties } from "react";
import { recall, remember } from "./api";
import { Surface } from "./Surface";
import okabe from "./portraits/okabe.webp";
import kyouma from "./portraits/kyouma.webp";
import mayuri from "./portraits/mayuri.webp";
import daru from "./portraits/daru.webp";
import makise from "./portraits/makise.webp";
import amadeus from "./portraits/amadeus.webp";
import moeka from "./portraits/moeka.webp";
import luka from "./portraits/luka.webp";
import faris from "./portraits/faris.webp";
import suzuha from "./portraits/suzuha.webp";
import maho from "./portraits/maho.webp";
import kagari from "./portraits/kagari.webp";
import yuki from "./portraits/yuki.webp";
import upa from "./portraits/upa.webp";
import meter from "./portraits/meter.webp";
import "./characters.css";

// Artwork IDs are browser preferences. Forms can share a Labmem number.
type Portrait = {
  id: string;
  name: string;
  member?: string;
  color: string;
  src: string;
};

const defaultPortrait: Portrait = {
  id: "amadeus",
  name: "AMADEUS",
  color: "#ff8968",
  src: amadeus,
};
const portraits: Portrait[] = [
  {
    id: "okabe",
    member: "001",
    name: "冈部伦太郎",
    color: "#c7d4ed",
    src: okabe,
  },
  {
    id: "kyouma",
    member: "001",
    name: "凤凰院凶真",
    color: "#9eb9ef",
    src: kyouma,
  },
  {
    id: "mayuri",
    member: "002",
    name: "椎名真由理",
    color: "#93cbff",
    src: mayuri,
  },
  { id: "daru", member: "003", name: "桥田至", color: "#ffac58", src: daru },
  {
    id: "makise",
    member: "004",
    name: "牧濑红莉栖",
    color: "#ffae8f",
    src: makise,
  },
  defaultPortrait,
  {
    id: "moeka",
    member: "005",
    name: "桐生萌郁",
    color: "#f7c373",
    src: moeka,
  },
  { id: "luka", member: "006", name: "漆原琉华", color: "#c5a4f1", src: luka },
  {
    id: "faris",
    member: "007",
    name: "菲利斯喵喵",
    color: "#ff96c4",
    src: faris,
  },
  {
    id: "suzuha",
    member: "008",
    name: "阿万音铃羽",
    color: "#eec278",
    src: suzuha,
  },
  {
    id: "maho",
    member: "009",
    name: "比屋定真帆",
    color: "#a6d98a",
    src: maho,
  },
  {
    id: "kagari",
    member: "010",
    name: "椎名篝",
    color: "#ff7379",
    src: kagari,
  },
  {
    id: "yuki",
    member: "011",
    name: "阿万音由季",
    color: "#ffaa86",
    src: yuki,
  },
  { id: "upa", name: "金属乌帕", color: "#bfdef4", src: upa },
];

const accent = (p: Portrait) => ({ "--ink": p.color }) as CSSProperties;

export function initialArtwork() {
  const id = recall("artwork");
  // The original "kurisu" preference referred to the AMADEUS illustration.
  if (id === "surface") return null;
  if (id === "kurisu") return defaultPortrait;
  return portraits.find((p) => p.id === id) ?? defaultPortrait;
}

function Identity({ portrait }: { portrait: Portrait | null }) {
  return (
    <>
      {portrait?.member && <small>Labmem {portrait.member}</small>}{" "}
      <b>{portrait?.name ?? "原版曲面"}</b>
    </>
  );
}

export function ChatBackdrop({ artwork }: { artwork: Portrait }) {
  return (
    <div
      className="lf-chat-backdrop"
      data-artwork={artwork.id}
      style={accent(artwork)}
      aria-hidden="true"
    >
      <img className="lf-chat-wave" src={artwork.src} alt="" />
      <div className="lf-chat-portrait">
        <img src={artwork.src} alt="" />
        <span>
          <Identity portrait={artwork} />
        </span>
      </div>
      <img className="lf-chat-meter" src={meter} alt="" />
    </div>
  );
}

export function CharacterPicker({
  current,
  onChange,
}: {
  current: Portrait | null;
  onChange: (next: Portrait | null) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  function choose(next: Portrait | null) {
    remember("artwork", next?.id ?? "surface");
    onChange(next);
    dialog.current?.close();
  }
  return (
    <>
      <button
        className="lf-character-trigger"
        aria-label="切换展示角色"
        aria-haspopup="dialog"
        aria-description={current?.name ?? "原版曲面"}
        title="切换展示角色"
        style={current ? accent(current) : undefined}
        onClick={() => {
          setOpen(true);
          dialog.current?.showModal();
        }}
      >
        {current ? (
          <span className="lf-art">
            <img src={current.src} alt={current.name} draggable={false} />
            {current.src !== amadeus && (
              <span aria-hidden="true">
                <Identity portrait={current} />
              </span>
            )}
          </span>
        ) : (
          <Surface />
        )}
        <span className="lf-identity">
          <i />
          <Identity portrait={current} />
          <ChevronDown size={14} />
        </span>
      </button>
      <dialog
        ref={dialog}
        className="lf-gallery"
        aria-label="选择展示角色"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
      >
        <div className="lf-gallery-inner">
          <div className="lf-gallery-head">
            <div>
              <div className="eyebrow">
                <span /> LABFLOW
              </div>
              <h2>选择展示角色</h2>
            </div>
            <button
              className="lf-icon"
              aria-label="关闭角色选择"
              onClick={() => dialog.current?.close()}
            >
              <X size={18} />
            </button>
          </div>
          <div className="lf-gallery-list">
            {open &&
              [...portraits, null].map((p) => (
                <button
                  key={p?.id ?? "surface"}
                  type="button"
                  className="lf-portrait"
                  style={p ? accent(p) : undefined}
                  aria-pressed={current === p}
                  onClick={() => choose(p)}
                >
                  {p ? <img src={p.src} alt="" /> : <Surface />}
                  <span>
                    <Identity portrait={p} />
                    {current === p && <Check size={16} />}
                  </span>
                </button>
              ))}
          </div>
        </div>
      </dialog>
    </>
  );
}
