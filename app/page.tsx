"use client";

import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ChevronDown, ChevronRight, Menu, Moon, RefreshCw, Search, Sun, X } from "lucide-react";
import { MODULES, ModuleWorkspace, type MarketPayload } from "./components/workspaces";

const GROUPS=["Markets","Fixed income","Quantitative tools","Risk","Portfolio","Research"];
const QUICK_ACCESS=["Dashboard","Financial Reports","Kenyan Market","Yield Curve","Portfolio Intelligence"];

export default function Home(){
  const [active,setActive]=useState("Dashboard");
  const [data,setData]=useState<MarketPayload|null>(null);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState("");
  const [dark,setDark]=useState(false);
  const [menu,setMenu]=useState(false);
  const [cookie,setCookie]=useState(false);
  const [navSearch,setNavSearch]=useState("");
  const [expandedGroups,setExpandedGroups]=useState<Record<string,boolean>>({});

  const refreshData=useCallback(async()=>{
    setLoading(true);
    try{
      const response=await fetch("/api/market",{cache:"no-store"});
      const payload=await response.json() as MarketPayload & {error?:string};
      if(!response.ok||!payload.health?.database_connected){
        throw new Error(payload.error||"Market database is not reachable.");
      }
      setData(payload);
      setError("");
    }catch{
      setError("The market data service could not reach its database. Stored market values are not being presented as live.");
    }finally{
      setLoading(false);
    }
  },[]);

  useEffect(()=>{
    setCookie(!localStorage.getItem("kfa-cookie-choice"));
    setDark(localStorage.getItem("kfa-theme")==="dark");
    void refreshData();
    const interval=window.setInterval(()=>void refreshData(),300000);
    return()=>window.clearInterval(interval);
  },[refreshData]);

  useEffect(()=>{
    const syncFromAddress=()=>{
      const requested=new URLSearchParams(window.location.search).get("module");
      setActive(MODULES.some(item=>item.name===requested)?requested||"Dashboard":"Dashboard");
    };
    syncFromAddress();
    window.addEventListener("popstate",syncFromAddress);
    return()=>window.removeEventListener("popstate",syncFromAddress);
  },[]);

  useEffect(()=>{
    const selected=MODULES.find(item=>item.name===active);
    if(selected&&!QUICK_ACCESS.includes(selected.name)){
      setExpandedGroups(current=>current[selected.group]?current:{...current,[selected.group]:true});
    }
  },[active]);

  const choose=(name:string)=>{
    setActive(name);
    setMenu(false);
    const address=new URL(window.location.href);
    if(name==="Dashboard")address.searchParams.delete("module");
    else address.searchParams.set("module",name);
    window.history.pushState({module:name},"",address.pathname+address.search+address.hash);
    window.scrollTo({top:0,behavior:"smooth"});
  };
  const consent=()=>{
    localStorage.setItem("kfa-cookie-choice","essential-only");
    setCookie(false);
  };
  
  const status=loading&&!data?"CONNECTING":error?"DATA CONNECTION ISSUE":data?.health?.database_connected?"NEON DATABASE":"DATABASE OFFLINE";

  return <div className={dark?"app-shell dark":"app-shell"}>
    <aside className={menu?"sidebar open":"sidebar"}>
      <div className="brand">
        <div className="brand-mark">K</div>
        <div><strong>KENYA FINANCIAL</strong><small>ANALYTICS · RESEARCH TERMINAL</small></div>
        <button className="mobile-menu close-menu" onClick={()=>setMenu(false)} aria-label="Close navigation"><X size={17}/></button>
      </div>
      <section className="nav-group quick-access">
        <div className="nav-label">START HERE</div>
        <div className="nav-list">
          {QUICK_ACCESS.map(name=>{
            const item=MODULES.find(module=>module.name===name)!;
            const Icon=item.icon;
            return <button key={item.name} onClick={()=>choose(item.name)} className={active===item.name?"nav-item active":"nav-item"} aria-current={active===item.name?"page":undefined}>
              <Icon size={15} strokeWidth={1.8}/><span>{item.name}</span>
            </button>;
          })}
        </div>
      </section>
      <label className="nav-search">
        <Search size={14}/>
        <input value={navSearch} onChange={event=>setNavSearch(event.target.value)} placeholder="Find a tool or report" aria-label="Find a tool or report"/>
        {navSearch&&<button type="button" onClick={()=>setNavSearch("")} aria-label="Clear search"><X size={13}/></button>}
      </label>
      <div className="nav-label all-tools-label">{navSearch.trim()?"SEARCH RESULTS":"ALL TOOLS"}</div>
      {navSearch.trim()
        ? <div className="nav-list">
            {MODULES.filter(item=>item.name.toLowerCase().includes(navSearch.trim().toLowerCase())||item.desc.toLowerCase().includes(navSearch.trim().toLowerCase())).map(item=>{
              const Icon=item.icon;
              return <button key={item.name} onClick={()=>{choose(item.name);setNavSearch("");}} className={active===item.name?"nav-item active":"nav-item"} aria-current={active===item.name?"page":undefined}>
                <Icon size={15} strokeWidth={1.8}/><span>{item.name}</span>
              </button>;
            })}
            {!MODULES.some(item=>item.name.toLowerCase().includes(navSearch.trim().toLowerCase())||item.desc.toLowerCase().includes(navSearch.trim().toLowerCase()))&&<p className="nav-empty">No matching tools. Try “market”, “bond” or “report”.</p>}
          </div>
        : GROUPS.map(group=>{
            const items=MODULES.filter(item=>item.group===group&&!QUICK_ACCESS.includes(item.name));
            if(!items.length)return null;
            const expanded=Boolean(expandedGroups[group]);
            return <section className="nav-group" key={group}>
              <button className="nav-group-toggle" onClick={()=>setExpandedGroups(current=>({...current,[group]:!current[group]}))} aria-expanded={expanded}>
                <span>{group}</span>{expanded?<ChevronDown size={14}/>:<ChevronRight size={14}/>}
              </button>
              {expanded&&<div className="nav-list">
                {items.map(item=>{
                  const Icon=item.icon;
                  return <button key={item.name} onClick={()=>choose(item.name)} className={active===item.name?"nav-item active":"nav-item"} aria-current={active===item.name?"page":undefined}>
                    <Icon size={15} strokeWidth={1.8}/><span>{item.name}</span>
                  </button>;
                })}
              </div>}
            </section>;
          })}
      <div className="side-foot">
        <div className="source-line"><span className="status-dot"/>{data?.health?.database_connected?"Database connected":"Database status unverified"}</div>
        <div>Market observations attributed to the Central Bank of Kenya.</div>
        <div>© {new Date().getFullYear()} Kenya Financial Analytics</div>
      </div>
    </aside>

    <main className="main">
      <header className="topbar">
        <div className="topbar-left">
          <button className="mobile-menu" onClick={()=>setMenu(true)} aria-label="Open navigation"><Menu size={18}/></button>
          <span className="crumb">Research terminal <ChevronRight size={12} style={{verticalAlign:"middle"}}/> {active}</span>
        </div>
        <div className="top-actions">
          <span className={data?.health?.database_connected&&!error?"status-pill":"status-pill status-warning"}>
            <i className="status-dot"/>{status}
          </span>
          <button className="theme-button" onClick={()=>setDark(value=>{const next=!value;localStorage.setItem("kfa-theme",next?"dark":"light");return next;})} aria-label="Toggle colour theme" title="Toggle colour theme">
            {dark?<Sun size={16}/>:<Moon size={16}/>}
          </button>
          <button className="theme-button" onClick={()=>void refreshData()} disabled={loading} aria-label="Refresh data" title="Refresh market data">
            <RefreshCw size={15}/>
          </button>
        </div>
      </header>

      <div className="content">
        <div className="welcome-row">
          <div>
            <div className="eyebrow">KENYAN MARKETS · QUANTITATIVE RESEARCH</div>
            <h1 className="page-title">{active==="Dashboard"?"Market overview":active}</h1>
            <p className="sub-title">{MODULES.find(item=>item.name===active)?.desc}</p>
          </div>
          <div className="date-note"><span>Latest stored CBK observations</span><strong>FX · {data?.health?.latest_fx_observation||"—"}</strong><strong>Treasury bills · {data?.health?.latest_bill_observation||"—"}</strong></div>
        </div>

        {error&&<div className="service-warning"><strong>Data connection needs attention.</strong><span>{error}</span><button className="text-action" onClick={()=>void refreshData()}>Try again</button></div>}

        <AnimatePresence mode="wait">
          <motion.div key={active} initial={false} animate={{opacity:1,y:0}} exit={{opacity:0,y:-4}} transition={{duration:.2}}>
            <ModuleWorkspace name={active} data={data} loading={loading} error={error}/>
          </motion.div>
        </AnimatePresence>

        <footer className="footer">
          <span>© {new Date().getFullYear()} Kenya Financial Analytics · Independent research workspace</span>
          <span><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/cookies">Cookies</a><a href="https://www.centralbank.go.ke/" target="_blank" rel="noreferrer">CBK source</a></span>
        </footer>
      </div>
    </main>

    {menu&&<button className="mobile-overlay" onClick={()=>setMenu(false)} aria-label="Close navigation overlay"/>}
    {cookie&&<div className="cookie-banner">
      <div><strong style={{fontSize:12}}>Cookie and browser storage notice</strong><p>Essential browser storage remembers your display preference and cookie choice. Optional analytics and advertising trackers are not enabled. Read our <a href="/cookies">cookie notice</a>.</p></div>
      <div className="cookie-actions"><button onClick={consent}>Got it</button></div>
    </div>}
  </div>;
}
