import {ClosingExport} from "./ClosingExport";
import {ClosingProgress} from "./ClosingProgress";
import {ActionablesResult} from "./ActionablesResult";
import {useValueCalculation} from "./ValueCalculation";
import {decisionFields} from "./valueCalculations";
import {ScoreCalculation} from "./ScoreCalculation";
import {BottomScoreResults, nativeScoreResult} from "./BottomScoreResults";
import Link from "next/link";
import {useState} from "react";
import {defaultDiscovery,thresholdName,filterKeys} from "./DiscoveryEditor";
import type {Model} from "./useBottomFishing";
import {route} from "./model";
import {TradingViewSymbolLink} from "@/components/shared/TradingViewSymbolLink";
import {FrozenPortfolioCsv} from "@/components/screeners/PortfolioCsvTable";
import {Table as ScorecardTable} from "../ScorecardPresentation";
import type {ReactNode} from "react";
import {date, num, type Output, type Stage} from "./model";

export function Table({headers,rows,empty}:{headers:string[]; rows:{key:string;cells:ReactNode[]}[];empty:string}) {
  return <ScorecardTable columns={headers} rows={rows} empty={empty}/>;
}

export function Decisions({output}:{output:Output}) {
  const calculation = useValueCalculation(output);
  const {state} = output;
  const rows = state.rows ?? [];
  const entries = rows.filter(r=>r.qty);
  const amount = entries.reduce((sum,r)=>sum+(r.qty??0)*(r.price??0),0);
  const shadow = state.setup_shadow?.paper_preview;
  return <div className="space-y-3">
    <p className="text-sm">{entries.length} sized entries · Total ₹{num(amount)} · Market data {date(state.market_as_of ?? state.at)} IST</p>
    <ActionablesResult state={state}/>
    {state.error && <p role="alert" className="text-sm text-red-700">{state.error}</p>}
    <Table headers={["Stock","Decision","Score /100","Price ₹","Breakout ₹","Max buy ₹","Qty","Amount ₹","Stop ₹","Target ₹","Net R/R"]}
      rows={rows.map(r=>({key:r.symbol,cells:[<TradingViewSymbolLink key="stock" symbol={r.symbol}/>,calculation.button(r,"reason"),<ScoreCalculation key="score" row={r} output={output}/>,...decisionFields.map(field => calculation.button(r,field))]}))}
      empty={state.status === "failed" ? "No final basket was produced by this run." : state.at ? "No entry qualified in this run." : "Awaiting the first completed run."}/>
    {shadow && <details className="space-y-2">
      <summary className="cursor-pointer font-semibold">Shadow paper preview · {shadow.sized} sized</summary>
      <p className="text-sm text-slate-600">Setup method v{state.setup_shadow?.version} · {shadow.evaluated} assessed under the same paper sizing limits.</p>
      <Table headers={["Stock", "Shadow score /100", "Shadow decision", "Paper quantity"]}
        empty="No shadow paper rows were saved."
        rows={shadow.rows.map(row => ({key:row.symbol,cells:[
          <TradingViewSymbolLink key="stock" symbol={row.symbol}/>, row.score ?? "—", row.reason, row.qty ?? "—",
        ]}))}/>
    </details>}
    {calculation.popup()}
  </div>;
}

export function CloudResults({output,model}:{output?:Output|null;model:Model}) {
  const [error,setError]=useState(""),[busy,setBusy]=useState(false);
  const data=model.data;
  const discovery=data?.settings.discovery??defaultDiscovery;
  async function setMinimum(minimum:number) {
    if(!data||busy||minimum===discovery.minimum)return;
    setBusy(true);setError("");
    try{await model.save({...data.settings,discovery:{...discovery,minimum}},data.version);}
    catch(e){setError(String(e));}finally{setBusy(false);}
  }
  const chooser=<select aria-label="Minimum discovery filters to pass" value={discovery.minimum} disabled={busy||!data}
    className="rounded border border-indigo-300 bg-white px-2 py-1 font-semibold text-indigo-800" onChange={e=>void setMinimum(Number(e.target.value))}>
    {[5,4,3,2].map(n=><option key={n} value={n}>{thresholdName(n)}</option>)}</select>;
  const current=output && (!output.version || output.version===data?.version);
  return <><Link className="inline-block rounded-full border border-indigo-200 px-4 py-2 text-sm font-semibold text-indigo-800" href={route+"/screen?view=columns"}>Edit Columns</Link>
    {data && <ClosingExport model={model} data={data}/>}
    {error&&<p role="alert">{error}</p>}
    {current && output?.state.original_results ? <StageOutput stage="screen" output={output} model={model} chooser={chooser} liveScreen/> :
      <>{chooser}{current && output?.state.setups ? <StageOutput stage="screen" output={output} liveScreen/> : <p role="status">Waiting for cloud results for the current saved query.</p>}</>}
  </>;
}

export function StageOutput({stage,output,model,chooser,liveScreen=false}:{stage:Stage;output:Output;model?:Model;chooser?:ReactNode;liveScreen?:boolean}) {
  const {state} = output;
  const query = state.screen_query?.text ?? output.settings?.screen_query;
  const scan = state.scans?.at(-1);
  const setups = Object.entries(state.setups??{});
  if (stage==="sync") {
    const kite = state.kite_sync;
    if (!kite) return <p>No Kite snapshot was saved for this run.</p>;
    return <><p>Kite portfolio synced {date(kite.captured_at)} IST · {num(kite.holdings_count)} holdings</p>
      {kite.holdings ? <>
        <p>Market value ₹{num(kite.holdings_market_value)} · Total P&amp;L ₹{num(kite.holdings_pnl)} · Available margin ₹{num(kite.available_margin)}</p>
        <Table headers={["Stock","Exchange","Qty","Avg. cost ₹","Last price ₹","Invested ₹","Market value ₹","P&L ₹","Day change %"]}
          rows={kite.holdings.map(h=>({key:h.exchange+":"+h.tradingsymbol,cells:[
            <TradingViewSymbolLink key="stock" symbol={h.exchange+":"+h.tradingsymbol}/>,h.exchange,num(h.quantity),num(h.average_price),
            num(h.last_price),num(h.invested_value),num(h.market_value),num(h.pnl),num(h.day_change_percentage)]}))}
          empty="Kite returned no holdings at this sync."/>
      </> : <p>Stock details are unavailable for this capture. Run Bottom Fishing to save a fresh portfolio.</p>}</>;
  }
  if (stage==="screen" && (query || state.original_results)) {
    const report = state.original_results;
    const cloud = output.mode==="Cloud screen" || report?.source==="Cred-X cloud";
    const heading = report?.closing_edition ? "Closing query matches" :
      cloud ? (liveScreen ? "Live query matches" : "Saved query matches") : "Original Screener query matches";
    const filters = filterKeys;
    const minimum=report?.minimum??output.settings?.discovery?.minimum??5;
    const label=thresholdName(minimum);
    const columns=model?.data?.columns;
    const names=columns?.names??report?.column_names??[];
    const imported=columns?.session && columns.session===state.market_as_of?.slice(0,10)?columns.imported:{};
    const qualified=(row:NonNullable<typeof report>["rows"][number])=>filters.filter(k=>row[k]===true).length>=minimum;
    const mark = (value?:boolean) => value == null ? "Unavailable" : value ? "✓ Pass" : "✕ Fail";
    return <>
      <h3 className="font-semibold">{heading}</h3>
      {query && <details><summary>Query used in this run</summary><pre className="whitespace-pre-wrap">{query}</pre></details>}
      {state.error && <p role="alert">{state.error}</p>}
      {report ? <>
        <ClosingProgress report={report}/>
        {report.closing_export ? <p>{report.closing_export.total} Screener results for {report.closing_export.session} · {report.rows.length} matched to the BFS universe · {report.closing_export.excluded.length} outside the universe · {report.closing_export.unresolved.length} unresolved listing identities</p>
          : cloud ? <p>{report.rows.length} confirmed query matches across {num(report.universe_size)} listings · {num(report.unknown)} awaiting evidence · Cloud scan {date(report.at)} IST</p>
          : <p>{report.rows.length} of {num(report.total)} original matches captured · {report.source ?? "Screener.in"} · {date(report.at)} IST</p>}
        <p>{report.rows.filter(qualified).length} qualified under {label}{state.market_as_of && <> · Candle cutoff {date(state.market_as_of)} IST</>}</p>
        {report.discovery_undecided != null && report.discovery_undecided > 0 && <p>{num(report.discovery_undecided)} confirmed matches still need evidence to decide discovery eligibility.</p>}
        {report.missing_counts && Object.keys(report.missing_counts).length > 0 && <details>
          <summary>Missing query evidence</summary>
          <ul>{Object.entries(report.missing_counts).sort((a,b)=>b[1]-a[1]).map(([field,count])=><li key={field}>{field} · {num(count)} listings</li>)}</ul>
          <ul>{Object.entries(report.pending_sample ?? Object.fromEntries(Object.entries(report.pending_inputs ?? {}).slice(0,12).map(([k,v])=>[k,v.missing]))).map(([listing,fields])=><li key={listing}>{listing} · {fields.join(", ")}</li>)}</ul>
        </details>}
        {report.error && <p role="alert">{report.error}</p>}
        <ScorecardTable columns={["Company","Symbol","Universe","Liquidity","Support touches","Rebound","Discovery price",label,...names]} headerContent={chooser?{[label]:chooser}:undefined}
          rows={report.rows.map(row=>{
            const values = filters.map(key=>row[key]);
            const key=(row.exchange??"NSE")+":"+row.symbol;
            const count=values.filter(v=>v===true).length;
            const possible=count+values.filter(v=>v==null).length;
            return {key,cells:[row.name,<TradingViewSymbolLink key="stock" symbol={row.symbol.includes(":")?row.symbol:(row.exchange??"NSE")+":"+row.symbol}/>,...values.map(mark),
              (qualified(row)?"✓ Qualified":possible<minimum?"✕ Excluded":"Unconfirmed")+" ("+count+"/5)",
              ...names.map(name=>{const native=imported?.[key]?.[name];const v=native??row.columns?.[name];
                const source=native!=null?"Screener CSV":name.startsWith("Volume")||name.includes("DMA")?(row.exchange??"NSE")+" listing · Upstox":"Issuer or exchange observation";
                const status=row.column_status?.[name];
                const missing=status==="insufficient_history"?"Insufficient listing history":status==="missing_price"?"Current price unavailable":status==="ready"?"Unavailable from source":status==="retry"?"Retry scheduled":status==="loading"?"Loading":num(undefined);
                const detail=native==null && source==="Issuer or exchange observation" && row.issuer_observed_at
                  ? [source,row.issuer_quarter,date(row.issuer_observed_at)+" IST"].filter(Boolean).join(" · ") : source;
                return <span key={name} title={v==null?missing:detail}>{v==null?missing:num(v)}</span>;})]};
          })}
          empty={cloud ? (report.complete && report.edition?.ready !== false ? "No stocks matched this query." : "No confirmed matches yet. Coverage is partial.") : report.complete?"Screener returned zero matches for this query.":"Original query results unavailable."}/>
      </> : cloud ? <p>Current query results unavailable.</p> : <p>This run did not capture the original Screener result list. Run the query again to populate the comparison.</p>}
    </>;
  }
  if (stage==="screen") return <><p>{setups.length} discovered · {num(scan?.current_candles)} / {num(scan?.patterns)} support patterns with a current candle</p>
    {scan?.query_passed!=null && <p>{num(scan.query_passed)} passed the query · {num(scan.query_excluded)} excluded · {num(scan.query_missing)} with missing query data</p>}
    {query && <details><summary className="cursor-pointer text-indigo-700">Query used in this run</summary><pre className="mt-2 whitespace-pre-wrap">{query}</pre></details>}
    <Table headers={["Stock","Discovered (IST)","Discovery ₹","Support ₹","Range high ₹","Setup"]} empty="No setups recorded." rows={setups.map(([k,v])=>({key:k,cells:[<TradingViewSymbolLink key="stock" symbol={k}/>,date(v.discovered),num(v.discovery),num(v.low),num(v.high),v.invalid?"Support broken":"In range at discovery"]}))}/></>;
  if (stage==="score") {
    const report=state.original_results, minimum=report?.minimum??output.settings?.discovery?.minimum??5;
    const passed=report?.rows.filter(r=>filterKeys.filter(k=>r[k]===true).length>=minimum).length??0;
    return <>{state.scored_at && report && <p className="text-sm text-slate-700">{report.rows.length} query matches · {passed} qualified under <strong>{thresholdName(minimum)}</strong> · {(state.rows??[]).filter(r=>r.score!=null).length} scored.
      {state.scorecard_inputs && <> Stage 3 used the runs selected in Inputs.</>}</p>}
      {state.scorecard_inputs?.csv_imports?.map(source => <FrozenPortfolioCsv key={source.portfolio_upload_id ?? source.filename}
        source={source} market="india" />)}
      <BottomScoreResults result={nativeScoreResult(output)} view="calculations" empty={state.scored_at
        ? (output.settings?.inputs?.length===0 ? "Scorecard ran with the screen input disabled." : "Scorecard ran. No eligible listings among the confirmed results.")
        : "No scored listings recorded."}/></>;
  }
  return <Decisions output={output}/>;
}

export function StockFlow({output,stage}:{output:Output;stage?:Stage}) {
  const calculation = useValueCalculation(output);
  const s=output.state, rows=new Map((s.rows??[]).map(r=>[r.symbol,r]));
  const symbols=Array.from(new Set([...Object.keys(s.setups??{}),...rows.keys()]));
  if (stage==="score") return <BottomScoreResults result={nativeScoreResult(output)} view="flow"/>;
  return <><p>{num(s.sync?.covered)} histories synced · {symbols.length} discovered · {Array.from(rows.values()).filter(r=>r.score!=null).length} scored</p>
    <Table headers={["Stock","Screen (IST)","Score /100","Stage 4 decision","Qty"]} empty="No stocks have progressed through the screen." rows={symbols.map(k=>{
      const row=rows.get(k);return {key:k,cells:[<TradingViewSymbolLink key="stock" symbol={k}/>,date(s.setups?.[k]?.discovered),row?<ScoreCalculation key="score" row={row} output={output}/>:"—",row?calculation.button(row,"reason"):"Outside selected scorecard inputs",row?calculation.button(row,"qty"):"—"]};
    })}/>{calculation.popup()}</>;
}
