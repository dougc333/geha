import { DemoComponent } from '../DemoContext'

const BENDAMUSTINE_DOCUMENT = 'coverage-policies/geha-coverage-policy-bendamustine.pdf'

interface PanelState {
  loading: boolean
  pythonPath: string
  pythonCode: string
  specPath: string
  specJson: string
  loaded: boolean
}

export class BendamustineCodeSpecPanel extends DemoComponent<Record<string, never>, PanelState> {
  state: PanelState = {
    loading: false,
    pythonPath: '',
    pythonCode: '',
    specPath: '',
    specJson: '',
    loaded: false,
  }

  componentDidMount(): void {
    this.maybeLoad()
  }

  componentDidUpdate(): void {
    this.maybeLoad()
  }

  private maybeLoad(): void {
    if (this.context.selectedDocument !== BENDAMUSTINE_DOCUMENT) return
    if (this.state.loaded || this.state.loading) return
    this.setState({ loading: true })
    void this.context.loadBendamustineCodeSpec()
      .then((data) => {
        this.setState({
          loading: false,
          loaded: true,
          pythonPath: data.python_path,
          pythonCode: data.python_code,
          specPath: data.spec_path,
          specJson: data.spec_json,
        })
      })
      .catch(() => {
        this.setState({ loading: false })
      })
  }

  render() {
    if (this.context.selectedDocument !== BENDAMUSTINE_DOCUMENT) {
      return null
    }
    const { loading, pythonPath, pythonCode, specPath, specJson } = this.state
    return (
      <section className="mx-auto max-w-[1600px] px-6 pb-10 lg:px-10">
        <div className="rounded-2xl border border-white/10 bg-slate-900/70 shadow-2xl shadow-black/20">
          <div className="border-b border-white/10 px-5 py-4">
            <div className="text-[10px] font-bold uppercase tracking-[.2em] text-emerald-300">
              Native extraction · Python &amp; Docling spec
            </div>
            <h2 className="mt-1 text-lg font-semibold text-white">
              Docling extraction code &amp; JSON document representation
            </h2>
          </div>
          {loading ? (
            <div className="px-5 py-10 text-center text-sm text-slate-400">
              Loading Python extraction code and Docling spec…
            </div>
          ) : (
            <div className="grid divide-y divide-white/10 lg:grid-cols-2 lg:divide-x lg:divide-y-0">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-slate-950/50 px-4 py-2.5">
                  <span className="text-xs font-semibold text-slate-200">Python extraction (Docling)</span>
                  <span className="truncate font-mono text-[10px] text-cyan-200" title={pythonPath}>
                    {pythonPath}
                  </span>
                </div>
                <pre className="h-[520px] overflow-auto bg-slate-950/80 p-4 font-mono text-xs leading-5 text-slate-200">
                  <code>{pythonCode}</code>
                </pre>
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 bg-slate-950/50 px-4 py-2.5">
                  <span className="text-xs font-semibold text-slate-200">Docling JSON spec</span>
                  <span className="truncate font-mono text-[10px] text-emerald-200" title={specPath}>
                    {specPath}
                  </span>
                </div>
                <pre className="h-[520px] overflow-auto bg-slate-950/80 p-4 font-mono text-xs leading-5 text-slate-200">
                  <code>{specJson}</code>
                </pre>
              </div>
            </div>
          )}
        </div>
      </section>
    )
  }
}
