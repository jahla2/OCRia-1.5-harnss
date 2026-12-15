import { cpSync, mkdirSync, existsSync, rmSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
const root=fileURLToPath(new URL("..",import.meta.url));
const source=join(root,"node_modules","pdfjs-dist");
const target=join(root,"public","pdf-assets");
if (!existsSync(source)) throw new Error("Run npm install first.");
rmSync(target,{recursive:true,force:true});
mkdirSync(target,{recursive:true});
for(const name of ["cmaps","standard_fonts","wasm","iccs"]) {
  if(existsSync(join(source,name))) cpSync(join(source,name),join(target,name),{recursive:true});
}
