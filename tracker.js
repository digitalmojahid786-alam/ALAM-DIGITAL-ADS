(function(){
  const s=document.currentScript, key=s && s.dataset.alamKey;
  if(!key) return;
  const api=s.src.replace(/\/tracker\.js.*$/,'');
  const slug=s.dataset.alamSlug;
  if(!slug) { console.error('ALAM tracker: missing data-alam-slug'); return; }
  const params=new URLSearchParams(location.search);
  async function join(){
    const payload={slug,referrer:document.referrer,user_agent:navigator.userAgent,
      utm_source:params.get('utm_source'),utm_medium:params.get('utm_medium'),
      utm_campaign:params.get('utm_campaign'),utm_content:params.get('utm_content'),
      fbclid:params.get('fbclid')};
    const click=await fetch(api+'/track/click',{method:'POST',headers:{'Content-Type':'application/json','X-Alam-Site-Key':key},body:JSON.stringify(payload)}).then(r=>r.json());
    if(!click.click_id) throw new Error('Tracking could not be initialized');
    const invite=await fetch(api+'/track/invite',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({click_id:click.click_id})}).then(r=>r.json());
    if(!invite.invite_url) throw new Error('Telegram invite could not be generated');
    location.href=invite.invite_url;
  }
  document.addEventListener('click',function(e){
    const a=e.target.closest('[data-alam-telegram]');
    if(!a)return;e.preventDefault();join().catch(err=>console.error('ALAM tracker:',err));
  });
})();
