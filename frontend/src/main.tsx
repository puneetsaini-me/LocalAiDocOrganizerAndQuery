import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

const API = "http://127.0.0.1:8000";

type Page = "Dashboard" | "Document RAG" | "Document Organizer" | "Document Library" | "RAG Inspector" | "Organization Inspector" | "MCP Settings" | "Settings";

async function api(path: string, options?: RequestInit) {
  const response = await fetch(API + path, {
    headers: { "Content-Type": "application/json", ...(options?.headers || {}) },
    ...options,
  });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

function App() {
  const [page, setPage] = useState<Page>("Dashboard");
  return (
    <div className="app">
      <aside>
        <h1>Doc<span>Intel</span></h1>
        <nav>
          {(["Dashboard","Document RAG","Document Organizer","Document Library","RAG Inspector","Organization Inspector","MCP Settings","Settings"] as Page[]).map(item =>
            <button key={item} className={page === item ? "active" : ""} onClick={() => setPage(item)}>{item}</button>
          )}
        </nav>
      </aside>
      <main>
        {page === "Dashboard" && <Dashboard />}
        {page === "Document RAG" && <RAG />}
        {page === "Document Organizer" && <Organizer />}
        {page === "Document Library" && <Library />}
        {page === "RAG Inspector" && <Inspector />}
        {page === "Organization Inspector" && <OrgInspector />}
        {page === "MCP Settings" && <MCPSettings />}
        {page === "Settings" && <Settings />}
      </main>
    </div>
  );
}

function Dashboard() {
  const [data, setData] = useState<any>(null);
  useEffect(() => { api("/api/dashboard").then(setData).catch(console.error); }, []);
  const counts = data?.counts || {};
  return <section>
    <header><div><p className="eyebrow">LOCAL WORKSPACE</p><h2>Dashboard</h2></div></header>
    <div className="cards">
      {[["Indexed documents", counts.documents || 0],["Organized documents", 0],["Total chunks",counts.chunks || 0],["Pending review",counts.pending_review || 0]].map(([label,value]) =>
        <article className="card" key={String(label)}><span>{label}</span><strong>{value}</strong></article>)}
    </div>
    <article className="panel"><h3>Recent queries</h3>
      {(data?.recent_queries || []).map((q: any) => <div className="row" key={q.id}><span>{q.query}</span><b>{q.status}</b></div>)}
      {!data?.recent_queries?.length && <p className="muted">No queries yet.</p>}
    </article>
  </section>;
}

function RAG() {
  const [query, setQuery] = useState("");
  const [sourceFolder, setSourceFolder] = useState("");
  const [answer, setAnswer] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [indexBusy, setIndexBusy] = useState(false);
  const [indexStatus, setIndexStatus] = useState("");
  const [progress, setProgress] = useState<any>(null);
  const [error, setError] = useState("");
  const index = async () => {
    setError("");
    setIndexStatus("");
    setProgress(null);
    if (!sourceFolder.trim()) {
      setError("Choose a source folder to index.");
      return;
    }
    setIndexBusy(true);
    try {
      const result = await api("/api/rag/index-folder", {
        method:"POST",
        body:JSON.stringify({source: sourceFolder.trim()}),
      });
      setProgress({
        status:"running",
        total:result.total,
        processed:0,
        indexed_chunks:0,
        percent:0,
        current_file:"",
      });
      const poll = window.setInterval(async () => {
        try {
          const job = await api(`/api/rag/index-jobs/${result.job_id}`);
          setProgress(job);
          if (job.status === "completed") {
            window.clearInterval(poll);
            setIndexBusy(false);
            setIndexStatus(`Indexed ${job.processed} of ${job.total} files; ${job.indexed_chunks || 0} chunks created.`);
          }
        } catch (e: any) {
          window.clearInterval(poll);
          setIndexBusy(false);
          setError(e.message);
        }
      }, 500);
    } catch (e: any) {
      setIndexBusy(false);
      setError(e.message);
    }
  };
  const ask = async () => {
    if (!query.trim()) return;
    setBusy(true);
    setError("");
    try { setAnswer(await api("/api/rag/ask",{method:"POST",body:JSON.stringify({query,limit:8,source_folder:sourceFolder.trim()||null})})); }
    catch (e: any) { setError(e.message); }
    finally { setBusy(false); }
  };
  return <section><header><div><p className="eyebrow">SEMANTIC SEARCH</p><h2>Document RAG</h2></div></header>
    <article className="panel rag-index">
      <div>
        <h3>Index a folder</h3>
        <label>Folder containing documents
          <input value={sourceFolder} onChange={e=>setSourceFolder(e.target.value)} placeholder="C:\\Users\\Name\\Documents" />
        </label>
        <p className="muted">The folder is scanned recursively. Leave it blank to index every processed document.</p>
      </div>
      <button onClick={index} disabled={indexBusy}>{indexBusy?"Scanning & Indexing…":"Scan & Index Folder"}</button>
      {progress && <div className="progress-block">
        <div className="progress-label">
          <span>{progress.status === "completed" ? "Indexing complete" : `Processing ${progress.processed || 0} of ${progress.total || 0} files`}</span>
          <b>{progress.percent || 0}%</b>
        </div>
        <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress.percent || 0}>
          <div className="progress-fill" style={{width:`${progress.percent || 0}%`}} />
        </div>
        {progress.current_file && <small>Exploring: {progress.current_file}</small>}
        <small>{progress.processed || 0} processed · {progress.indexed_chunks || 0} chunks indexed</small>
      </div>}
      {indexStatus && <p className="success">{indexStatus}</p>}
      {error && <p className="error">{error}</p>}
    </article>
    <article className="panel chat">
      <div className="answer">{answer ? <><p>{answer.answer}</p><h4>Sources</h4>{answer.citations.map((c:any)=><div className="citation" key={c.chunk_id}><b>{c.citation}</b> {c.filename} — page {c.page_number || "unknown"}</div>)}</> : <p className="muted">Ask a question about your indexed documents.</p>}</div>
      <div className="compose"><input value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>e.key==="Enter"&&ask()} placeholder="Ask across all indexed documents..." /><button onClick={ask} disabled={busy}>{busy?"Thinking…":"Ask"}</button></div>
    </article>
  </section>;
}

function Organizer() {
  const [source,setSource]=useState("");
  const [destination,setDestination]=useState("");
  const [instruction,setInstruction]=useState("Find payment receipts and separate by transaction year. Find flight tickets and separate by actual travel year. Keep invoices separate. Put uncertain documents in Review.");
  const [plan,setPlan]=useState<any>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [progress,setProgress]=useState<any>(null);
  const [result,setResult]=useState<any>(null);
  const preview=async()=>{
    setError("");setPlan(null);setResult(null);setProgress(null);
    if(!source.trim()||!destination.trim()){setError("Choose both source and destination folders.");return}
    setBusy(true);
    try {
      const started=await api("/api/organization/preview-jobs",{method:"POST",body:JSON.stringify({source,destination,instruction})});
      const poll=window.setInterval(async()=>{
        try {
          const job=await api(`/api/organization/preview-jobs/${started.job_id}`);
          setProgress(job);
          if(job.status==="plan_ready"){
            window.clearInterval(poll);setPlan(job.plan);setBusy(false);
          } else if(job.status==="failed"){
            window.clearInterval(poll);setBusy(false);setError(job.error||"Could not create organization plan.");
          }
        } catch(e:any) {window.clearInterval(poll);setBusy(false);setError(e.message)}
      },400);
    } catch(e:any){setBusy(false);setError(e.message)}
  };
  const execute=async()=>{
    if(!plan)return;
    setError("");setResult(null);
    try{
      const r=await api(`/api/organization/plans/${plan.id||plan.plan_id}/execute`,{method:"POST",body:JSON.stringify({})});
      setResult(r);
    }catch(e:any){setError(e.message)}
  };
  return <section><header><div><p className="eyebrow">COPY-ONLY ORGANIZATION</p><h2>Document Organizer</h2></div></header>
    <article className="panel controls">
      <label>Source folder<input value={source} onChange={e=>setSource(e.target.value)} placeholder="C:\\Documents\\Input"/></label>
      <label>Destination folder<input value={destination} onChange={e=>setDestination(e.target.value)} placeholder="C:\\Documents\\Organized"/></label>
      <label>Natural-language instructions<textarea value={instruction} onChange={e=>setInstruction(e.target.value)} /></label>
      <div className="actions"><button onClick={preview} disabled={busy}>{busy?"Scanning files…":"Build Organization Plan"}</button></div>
      {progress&&<div className="progress-block">
        <div className="progress-label"><span>{progress.status==="plan_ready"?"Scan complete":`Processing ${progress.processed||0} of ${progress.total||0} files`}</span><b>{progress.percent||0}%</b></div>
        <div className="progress-track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress.percent||0}><div className="progress-fill" style={{width:`${progress.percent||0}%`}}/></div>
        {progress.current_file&&<small>Processing: {progress.current_file}</small>}
        <small>{progress.processed||0} processed · {progress.total||0} files found</small>
      </div>}
      {error&&<p className="error">{error}</p>}
      {result&&<p className={result.failed?"error":"success"}>{result.status}: copied {result.successful} of {result.total} files; {result.failed} failed.</p>}
    </article>
    {plan&&<article className="panel"><h3>Organization Plan — {plan.items.length} files</h3><p className="muted">Review these proposed destinations. No files have been copied yet.</p><div className="table"><div className="table-head"><b>File</b><b>Category</b><b>Year</b><b>Destination</b></div>
      {plan.items.map((item:any)=><div className="table-row plan-row" key={item.id}>
        <span>{item.filename}</span>
        <span className="plan-evidence-cell"><b>{item.category}</b><small>{item.reason}</small>{item.warnings?.map((warning:string)=><small className="warning" key={warning}>{warning}</small>)}</span>
        <span className="plan-evidence-cell"><b>{item.extracted_year||item.year||"Unknown"}</b><small>{item.date_evidence||"No category-relevant date evidence"}</small></span>
        <span>{item.destination_folder}</span>
      </div>)}
    </div><div className="actions plan-actions"><button onClick={execute}>Proceed — Copy Files</button></div></article>}
  </section>;
}

function Library(){
  const [docs,setDocs]=useState<any[]>([]);
  const [search,setSearch]=useState("");
  const [error,setError]=useState("");
  useEffect(()=>{
    let active=true;
    const timer=window.setTimeout(()=>api(`/api/documents?search=${encodeURIComponent(search)}`)
      .then(rows=>{if(active){setDocs(rows);setError("")}})
      .catch(e=>{if(active)setError(e.message)}),200);
    return()=>{active=false;window.clearTimeout(timer)};
  },[search]);
  return <section><header><h2>Document Library</h2></header><article className="panel">
    <label className="library-search">Search files<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search filename, folder, or category"/></label>
    {error&&<p className="error">{error}</p>}
    <div className="table"><div className="library-table-head"><b>Filename</b><b>Type</b><b>Category</b><b>Added to library</b><b>Status</b></div>
      {docs.map(d=><div className="library-table-row" key={d.id}><span>{d.filename}</span><span>{d.file_type}</span><span>{d.category||"Unclassified"}</span><span>{d.added_at?new Date(d.added_at+"Z").toLocaleString():"—"}</span><span>{d.status}</span></div>)}
      {!docs.length&&!error&&<p className="muted">No matching documents.</p>}
    </div>
  </article></section>
}
function Inspector(){const [rows,setRows]=useState<any[]>([]);useEffect(()=>{api("/api/rag/traces").then(setRows).catch(console.error)},[]);return <section><header><h2>RAG Inspector</h2></header><article className="panel">{rows.map(r=><div className="row" key={r.id}><span>{r.query}</span><b>{r.status}</b><span>{r.duration_ms} ms</span></div>)}</article></section>}
function OrgInspector(){const [data,setData]=useState<any>(null);useEffect(()=>{api("/api/organization/history").then(setData).catch(console.error)},[]);return <section><header><h2>Organization Inspector</h2></header><article className="panel">{(data?.operations||[]).map((o:any)=><div className="row" key={o.id}><span>{o.status}</span><b>{o.successful}/{o.total}</b></div>)}</article></section>}
function MCPSettings(){return <section><header><h2>MCP Settings</h2></header><article className="panel"><p>Start the independent server:</p><code>python mcp_server.py</code><p className="muted">Use the stdio configuration in README.md for Cursor or Continue.</p></article></section>}
function Settings(){return <section><header><h2>Application Settings</h2></header><article className="panel settings"><label><input type="checkbox" defaultChecked /> Document RAG</label><label><input type="checkbox" defaultChecked /> Document Organizer</label><label>Ollama model<input defaultValue="qwen3:4b-instruct-2507-q4_K_M"/></label><label>Embedding model<input defaultValue="bge-small-en-v1.5"/></label></article></section>}

createRoot(document.getElementById("root")!).render(<App />);
