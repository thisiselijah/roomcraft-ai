"use client";

import { Component, type ReactNode } from "react";

type Props = { children: ReactNode; onError?: () => void };

/**
 * Draws nothing instead of taking the whole viewer down when a file fails to
 * load (a missing or broken PLY). Give it a `key` to try again.
 */
export default class LoadBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    this.props.onError?.();
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}
