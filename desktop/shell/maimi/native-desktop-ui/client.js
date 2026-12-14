// Company-owned desktop slots. No inspection of messages, workspaces or personal models.
window.__ModuleLoader__.load({
 id:'@megmeet/dsh-native-desktop-ui',
 factory:require=>{
  const {createElement:h}=require('react');
  function Mark() {
   return h('img',{src:'/megmeet-wordmark.svg',width:144,height:14,alt:'MEGMEET',draggable:false,
    'data-megmeet-sidebar-image':'wordmark-v1'});
  }
  function Hero() {
   return h('img',{src:'/chat-hero.png',width:84,height:84,alt:'MEGMEET',draggable:false,
    'data-megmeet-hero-image':'r5'});
  }
  const Brand=()=>null;
  return {inject:['slots'],apply(ctx){
   for(const [name,render] of [
    ['sidebar.brand.mark',Mark],['sidebar.brand.name',Brand],['conversation.hero.brand.mark',Hero],
   ])ctx.slots.inject(name,()=>ctx.slots.register({name},render));
   // The upstream layout projects the active session title plus a product
   // suffix. Observe only the title element and preserve the entire prefix.
   const title=document.head.querySelector('title');
   if(title)ctx.effect(()=>{
    function project() {
     const text=title.textContent || '',product='DeepSeek Harness';
     if(text===product || text.endsWith(' — '+product))
      title.textContent=text.slice(0,-product.length)+'麦格米特 MEGMEET';
    }
    const observer=new MutationObserver(project);
    observer.observe(title,{childList:true,characterData:true,subtree:true});
    project();return ()=>observer.disconnect();
   });
  }};
 }
});
