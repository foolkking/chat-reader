// Synthetic cards shared by the full ZIP comparison and Reader regressions.
const cases = [
  {name:'choice-props', words:['选择热源', 'A. 电能', 'B. 太阳能', '产生电能 0.8 kWh'], dil:{
    code:'const h=__dil.jsx;DIL.render(h("card",{},h("title",{},"选择热源"),h("radio-group",{value:"b"},h("choice",{value:"a",label:"A. 电能"}),h("choice",{value:"b",label:"B. 太阳能"})),h("stat",{label:"产生电能",value:0.8,unit:"kWh"})));',
    fallbackMarkdown:'选择热源',
  }},
  {name:'failed-quiz', words:['400 W 运行 2 小时产生多少电能？', '0.8 kWh', '0.4 × 2 = 0.8 kWh。'], dil:{
    code:'throw Error("synthetic unsupported component")', fallbackMarkdown:'太阳能发电量\n\n[开始测验]',
    appData:{opGenui:{componentResults:{quiz:{componentName:'LearningQuiz',status:'resolved',state:{
      title:'太阳能发电量', questions:[{prompt:'400 W 运行 2 小时产生多少电能？',options:[
        {value:'A',label:'8.0 kWh'},{value:'B',label:'0.8 kWh',feedback:'0.4 × 2 = 0.8 kWh。'}],correct_values:['B']}],
    }}}}},
  }},
  {name:'literal-rescue', words:['如果温度从 200 K 提高到 800 K，方均根速率如何变化？','1 倍','2 倍','速度与温度的平方根成正比。'], dil:{
    code:'const questions=[{q:"如果温度从 200 K 提高到 800 K，方均根速率如何变化？", options:["1 倍","2 倍"],why:"速度与温度的平方根成正比。"}];throw Error("synthetic compiler failure");',
    fallbackMarkdown:'实验小测验\n\n[重新测试]',
  }},
  {name:'alternate-structure', words:['Hidden details','x+1','y+2','console.log('], dil:{
    code:'const h=__dil.jsx;const [open]=DIL.useState(false,{key:"open"});DIL.render(h("card",{},h("text",{},"Default details"),open?h("box",{},h("title",{},"Hidden details"),h("math",{block:true,value:"x+1"}),h("math",{block:true,value:"y+2"}),h("code-block",{language:"js",value:"console.log(\\n  1\\n);\\nconsole.log(\\n  2\\n);"})):null));',
    fallbackMarkdown:'Default details',
  }},
  {name:'new-controls', words:['2026-12-05','低温','高温','120'], dil:{
    code:'const h=__dil.jsx;DIL.render(h("box",{},h("date-picker",{value:"2026-12-05"}),h("slider",{min:0,max:100,value:20,marks:[{value:0,label:"低温"},{value:100,label:"高温"}]}),h("table",{},h("table-row",{},h("table-cell",{header:true},"项"),h("table-cell",{header:true},"值"),h("table-cell",{header:true},"总计")),h("table-row",{},h("table-cell",{colSpan:2},"合计"),h("table-cell",{},"120")))));',
    fallbackMarkdown:'实验参数',
  }},
  {name:'sandbox-picture', words:['实验曲线', '实测温度', 'Original values'], image:true, dil:{
    code:'const h=__dil.jsx;DIL.render(h("card",{},h("title",{},"实验曲线"),h("image",{src:DIL.useConstants().chart,alt:"实测温度"}),h("text",{},"Original values")));',
    constants:{chart:'sandbox:/mnt/data/plot%20(1).png',csv:'sandbox:/mnt/data/values.csv'},fallbackMarkdown:'实验曲线',
  }},
];
function conversation(item) {
  return {id:'synthetic-'+item.name,conversation_id:'synthetic-'+item.name,title:'Synthetic '+item.name,current_node:'a',mapping:{
    q:{parent:null,children:['a'],message:{id:'question',author:{role:'user'},content:{content_type:'text',parts:['保存完整卡片。']}}},
    a:{parent:'q',children:[],message:{id:'answer',author:{role:'assistant'},content:{content_type:'text',parts:['Synthetic UI source']},
      metadata:{model_dil_v2:item.dil,content_references:item.refs||[]}}},
  }};
}
module.exports={cases,conversation};
