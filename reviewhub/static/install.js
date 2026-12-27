'use strict';
for(const button of document.querySelectorAll('button[data-copy]')){
  const initial=button.textContent;
  button.onclick=async()=>{
    const target=document.getElementById(button.dataset.copy);
    try{
      await navigator.clipboard.writeText(target.textContent);
      button.textContent='已复制';
    }catch{
      const selection=getSelection();
      selection.selectAllChildren(target);
      button.textContent='请手动复制选中内容';
    }
    setTimeout(()=>button.textContent=initial,2000);
  };
}
