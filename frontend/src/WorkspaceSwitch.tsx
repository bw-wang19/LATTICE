import { ArrowRight, Network, Plus, Waypoints } from "lucide-react";

export function FlowMark({ size = 16 }: { size?: number }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinejoin="round"
      strokeLinecap="round"
    >
      <path d="M4 14v-3a5 5 0 0 1 5-5h7m4 4v3a5 5 0 0 1-5 5H8M7 16l10-8" />
      <circle cx="5" cy="18" r="2.8" />
      <circle cx="19" cy="6" r="2.8" />
    </svg>
  );
}

export function WorkspaceBrand({ solo = false }: { solo?: boolean }) {
  return (
    <>
      <span className="brand-mark">
        {solo ? (
          <FlowMark size={23} />
        ) : (
          <Waypoints size={23} strokeWidth={1.7} />
        )}
      </span>
      <span>
        {solo ? "LabFlow" : "LATTICE"}
        <span className="brand-version">
          {solo ? "RESEARCH WORKFLOW" : "RESEARCH PREVIEW"}
        </span>
      </span>
    </>
  );
}

export function WorkspaceSwitch({ lab = false }: { lab?: boolean }) {
  return (
    <nav className="workspace-switch" aria-label="切换工作台">
      <a href="#lattice" aria-current={lab ? undefined : "page"}>
        <Network size={15} /> 对话图谱
      </a>
      <a href="#labflow" aria-current={lab ? "page" : undefined}>
        <FlowMark /> LabFlow
      </a>
    </nav>
  );
}

export function NewConversation({
  onClick,
  disabled,
}: {
  onClick: () => void;
  disabled: boolean;
}) {
  return (
    <button className="new-conversation" onClick={onClick} disabled={disabled}>
      <Plus size={17} />
      <span>新建对话</span>
      <span className="new-arrow">
        <ArrowRight size={15} />
      </span>
    </button>
  );
}
