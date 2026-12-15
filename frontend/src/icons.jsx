import React from "react";
const paths={
  scan:<><rect x="5" y="4" width="14" height="16" rx="2"/><path d="M8 9h8M8 13h8M8 17h5"/></>,
  folder:<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>,
  plus:<path d="M12 5v14M5 12h14"/>,
  upload:<><path d="M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4"/></>,
  file:<><path d="M6 3h8l4 4v14H6zM14 3v5h4M9 13h6M9 17h6"/></>,
  check:<path d="m5 12 4 4L19 6"/>,
  warning:<><path d="M12 3 2 21h20Z"/><path d="M12 9v5m0 3v.1"/></>,
  left:<path d="m15 6-6 6 6 6"/>,right:<path d="m9 6 6 6-6 6"/>,
  refresh:<><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/></>,
  layers:<><path d="m12 3 9 5-9 5-9-5Zm-9 9 9 5 9-5m-18 5 9 5 9-5"/></>,
  arrows:<><path d="M3 8h17m-5-5 5 5-5 5M21 16H4m5-5-5 5 5 5"/></>,
  database:<><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/></>,
  trash:<><path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7"/></>,
  close:<path d="m6 6 12 12M18 6 6 18"/>,
  download:<path d="M12 3v13m-5-5 5 5 5-5M4 18v3h16v-3"/>,
  search:<><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></>,
  clock:<><circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/></>
};
export function Icon({name,size=18,...props}){
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>{paths[name]||paths.file}</svg>;
}
