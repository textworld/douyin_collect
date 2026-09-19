import { Component } from "react";

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary]", error, info);
  }

  reset = () => this.setState({ error: null });

  render() {
    if (this.state.error) {
      return (
        <div style={{
          padding: 32, maxWidth: 720, margin: "64px auto",
          background: "var(--bg-card)", borderRadius: 12,
          color: "var(--text)",
        }}>
          <h2>出错了 🐞</h2>
          <pre style={{
            background: "var(--bg)", padding: 12, borderRadius: 6,
            overflow: "auto", whiteSpace: "pre-wrap",
            color: "var(--text-dim)",
          }}>{String(this.state.error?.message || this.state.error)}</pre>
          <button className="btn primary" onClick={() => location.reload()}>重新加载</button>
          <button className="btn" onClick={this.reset}>清除错误</button>
        </div>
      );
    }
    return this.props.children;
  }
}