import type {PropsWithChildren} from 'react';import './AppShell.css';
const links=[['/verify','PDF / Markdown'],['/compare','Parser comparison'],['/table-figure-review','Table / figure'],['/chunkingreview','Chunking'],['/durableworkflow','Durable workflow'],['/contextassy','Context assembly']];
export function AppShell({children}:PropsWithChildren){return <div className="app-shell"><nav className="app-nav">{links.map(([href,label])=><a key={href} className={location.pathname===href?'active':''} href={href}>{label}</a>)}</nav>{children}</div>}
