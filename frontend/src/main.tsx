import { lazy, StrictMode, Suspense, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

const Lattice = lazy(() => import("./App"));
const LabFlow = lazy(() => import("./labflow/LabFlow"));
const isLab = () => location.hash === "#labflow";

function Workspace() {
  const [lab, setLab] = useState(isLab);
  const [openedGraph, setOpenedGraph] = useState(!isLab());
  useEffect(() => {
    const change = () => {
      setLab(isLab());
      if (!isLab()) setOpenedGraph(true);
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  useEffect(() => {
    document.title = lab ? "LabFlow · LATTICE" : "LATTICE · 让思路连接";
  }, [lab]);
  return (
    <>
      {openedGraph && (
        <div hidden={lab}>
          <Suspense>
            <Lattice />
          </Suspense>
        </div>
      )}
      {lab && (
        <Suspense>
          <LabFlow />
        </Suspense>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Workspace />
  </StrictMode>,
);
