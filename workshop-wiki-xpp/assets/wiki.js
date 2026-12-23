"use strict";
const search = document.getElementById("search");
const buttons = [...document.querySelectorAll("[data-filter]")];
const questions = [...document.querySelectorAll(".q")];
const sections = [...document.querySelectorAll("[data-section]")];
let active = "all";
function filter() {
  const terms = search.value.normalize("NFKC").trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  let count = 0;
  for (const q of questions) {
    const matches = (active === "all" || active === q.dataset.group) && terms.every(x=>q.dataset.search.normalize("NFKC").toLocaleLowerCase().includes(x));
    q.hidden = !matches;
    if (matches) count++;
  }
  for (const section of sections) section.hidden = !section.querySelector(".q:not([hidden])");
  for (const b of buttons) b.setAttribute("aria-pressed",String(b.dataset.filter === active));
  document.getElementById("result").textContent = (terms.length || active !== "all" ? "找到 " : "共 ") + count + " 个问题";
  document.getElementById("empty").hidden = count > 0;
}
buttons.forEach(b=>b.addEventListener("click",()=>{active=b.dataset.filter;filter();}));
search.addEventListener("input",filter);
function clearFilter(){active="all";search.value="";filter();}
document.getElementById("reset").addEventListener("click",()=>{clearFilter();search.focus();});
document.addEventListener("keydown",e=>{
  if (e.key==="/" && !e.metaKey && !e.ctrlKey && !e.altKey && e.target!==search) {e.preventDefault();search.focus();}
  if(e.key==="Escape" && e.target===search) {clearFilter();search.focus();}
});
function reveal(id, scroll) {
  const node=document.getElementById(id); if (!node) return;
  if(node.closest(".q")?.hidden) clearFilter();
  if (node.classList.contains("claim")) {
    const original = node.closest(".round")?.querySelector(".original");
    if (original) original.open = true;
  }
  for(let x=node;x;x=x.parentElement) if(x.tagName==="DETAILS") x.open=true;
  if(scroll) node.scrollIntoView({block:"start",behavior:"instant"});
}
document.addEventListener("click",e=>{
  const hash=e.target.closest("a")?.getAttribute("href") || "";
  if(!hash.startsWith("#")) return;
  const id=decodeURIComponent(hash.slice(1));reveal(id,false);
  if(location.hash===hash) requestAnimationFrame(()=>reveal(id,true));
});
function openHash(){if(location.hash) reveal(decodeURIComponent(location.hash.slice(1)),true);}
window.addEventListener("hashchange",openHash);
window.addEventListener("load",openHash);
