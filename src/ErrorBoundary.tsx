import { Field, PanelSection, PanelSectionRow } from "@decky/ui";
import { Component, ReactNode } from "react";

import { TITLE } from "./util";

// Shows the error instead of a blank screen if something in the UI throws.
export class ErrorBoundary extends Component<{ children?: ReactNode }, { error: string | null }> {
  state = { error: null as string | null };

  static getDerivedStateFromError(e: unknown) {
    return { error: e instanceof Error ? `${e.message}\n${e.stack ?? ""}`.slice(0, 600) : String(e) };
  }

  render() {
    if (this.state.error) {
      return (
        <PanelSection title={`${TITLE} crashed`}>
          <PanelSectionRow>
            <Field label="Error" description={this.state.error} />
          </PanelSectionRow>
        </PanelSection>
      );
    }
    return this.props.children;
  }
}
