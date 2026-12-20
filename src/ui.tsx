import {
  ButtonItem,
  DialogBody,
  DialogControlsSection,
  DialogControlsSectionHeader,
  PanelSection,
  PanelSectionRow,
} from "@decky/ui";
import { ReactNode, createContext, useContext } from "react";

// The same components are used in the quick access menu (QAM) and on full screen pages.
// They need different containers, so Section/Row pick the right one.
const FullPageContext = createContext(false);

export function Section({ title, children }: { title?: string; children?: ReactNode }) {
  const fullPage = useContext(FullPageContext);
  if (!fullPage) {
    return <PanelSection title={title}>{children}</PanelSection>;
  }
  return (
    <DialogControlsSection>
      {title && <DialogControlsSectionHeader>{title}</DialogControlsSectionHeader>}
      {children}
    </DialogControlsSection>
  );
}

export function Row({ children }: { children?: ReactNode }) {
  const fullPage = useContext(FullPageContext);
  return fullPage ? <>{children}</> : <PanelSectionRow>{children}</PanelSectionRow>;
}

/** Wrap the content of a full screen page in this. */
export function PageBody({ children }: { children?: ReactNode }) {
  return (
    <DialogBody>
      <FullPageContext.Provider value={true}>{children}</FullPageContext.Provider>
    </DialogBody>
  );
}

const WRAP_STYLE = { whiteSpace: "normal", wordBreak: "break-all", overflowWrap: "anywhere" } as const;

/** Text that may contain long unbroken strings (paths): wraps inside its container instead of overflowing. */
export function Wrap({ children }: { children?: ReactNode }) {
  return <div style={WRAP_STYLE}>{children}</div>;
}

export function NavButton({ label, onClick, arrow = true }: { label: string; onClick: () => void; arrow?: boolean }) {
  return (
    <Row>
      <ButtonItem layout="below" onClick={onClick}>
        {arrow ? `${label}  >` : label}
      </ButtonItem>
    </Row>
  );
}
