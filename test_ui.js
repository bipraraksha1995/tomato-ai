// Exercise rendering and handler syntax without network access or admin secrets.
const elements={}
global.window={}
global.document={getElementById:id=>elements[id]??={style:{}}}
const script=require('fs').readFileSync('index.html','utf8').split('<script>')[1].split('</script>')[0]
new Function(script+`
const metrics={requests:1,p50:1,p95:3,errors:0,hit_rate:0,spend:0}
data={stats:metrics,experiment:{candidate:metrics},teams:[{id:1,config:{name:'<script>',budget_inr:1},metrics,spend:0,keys:['123']}],prompts:[{name:'intent',version:1}],jobs:[],traces:[{ts:0,id:'123',cost:0}],comparisons:[{cost:0,baseline_cost:0,status:200,match:true}]}
for(let i=0;i<tabs.length;i++){
 show(i)
 if($('view').innerHTML.includes('<script>'))throw Error('unsafe rendering')
 for(const m of $('view').innerHTML.matchAll(/on(?:click|change)="([^"]+)"/g))new Function(m[1])
 console.log(tabs[i])
}
`)()
