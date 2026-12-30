<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import './dataManager.css'

const ANCIENT_QUALITY_CHOICES = [
  { quality_id: 'ancient_legendary_gold', quality_name: '上古传说', quality_rank: 3.5, max_enhancement_level: 12, has_special_roll_rule: 1, notes: '上古前缀；强化上限与主词条上限沿用传说品质。' },
  { quality_id: 'ancient_mythic_red', quality_name: '上古神话', quality_rank: 4.5, max_enhancement_level: 16, has_special_roll_rule: 1, notes: '上古前缀；强化上限与主词条上限沿用神话品质。' },
]
const BASE_QUALITY_IDS = new Set(['rare_blue', 'epic_purple', 'legendary_gold', 'mythic_red'])
const setsOnly = ref(localStorage.getItem('eaia-sets-only') === '1')
watch(setsOnly, value => localStorage.setItem('eaia-sets-only', value ? '1' : '0'))

function augmentedCatalog(data) {
  const gearQualities = [...(data.gear_qualities || [])]
  for (const quality of ANCIENT_QUALITY_CHOICES) {
    if (!gearQualities.some(row => row.quality_id === quality.quality_id)) gearQualities.push(quality)
  }
  return {
    ...data,
    gear_qualities: gearQualities,
    stat_definitions: (data.stat_definitions || []).map(row => ({
      ...row,
      stat_type: row.stat_type?.toUpperCase(),
    })),
  }
}

const MODES = new Set(['dictionary','equipment','heroes','recommendation','scanner'])
const hash = ref(window.location.hash)
function syncHash() { hash.value = window.location.hash }
const route = computed(() => hash.value.replace(/^#\/?/, '') || 'heroes')
const view = computed(() => MODES.has(route.value) ? route.value : (route.value === 'simulation' ? 'recommendation' : 'heroes'))
const lang = ref(localStorage.getItem('eaia-language') || 'zh-CN')
const zh = computed(() => lang.value === 'zh-CN')
const busy = ref(false), message = ref(''), error = ref(''), search = ref('')
const TEXT={zh:{brand:'装备与英雄数据库',dictionary:'游戏数据',equipment:'已有装备',heroes:'英雄图鉴',recommendation:'装备推荐',scanner:'识别装备',add:'新增',edit:'编辑',del:'删除',save:'保存',cancel:'取消',search:'搜索',actions:'操作',seq:'序号',slot:'部位',set:'套装',quality:'品质',level:'强化',main:'主词条',sub:'副词条',status:'状态',upload:'上传 HeroCore',template:'下载数据模板',attr:'英雄属性',skills:'技能资料',talents:'天赋/额外机制',core:'HeroCore 可计算',nocore:'暂无 HeroCore',run:'开始配装计算',running:'HeroCore 计算中…',targetDef:'木桩防御',enemies:'目标数量',topK:'结果数量',trials:'精算随机次数',candidate:'每部位候选数',policy:'终结技策略',ed60:'等效60秒伤害',actual60:'实际前60秒',panel:'最终面板',build:'装备组合',delta:'距第一名',connect:'检测连接',start:'开始识别',stop:'停止',progress:'识别进度'},en:{brand:'Equipment & Hero Database',dictionary:'Game Data',equipment:'Inventory',heroes:'Hero Codex',recommendation:'Builds',scanner:'Scanner',add:'Add',edit:'Edit',del:'Delete',save:'Save',cancel:'Cancel',search:'Search',actions:'Actions',seq:'#',slot:'Slot',set:'Set',quality:'Quality',level:'Enhance',main:'Main Stat',sub:'Sub Stats',status:'Status',upload:'Upload HeroCore',template:'Download Template',attr:'Attributes',skills:'Skills',talents:'Talents / Extra Mechanics',core:'HeroCore Ready',nocore:'No HeroCore',run:'Run HeroCore Search',running:'Calculating…',targetDef:'Target DEF',enemies:'Targets',topK:'Results',trials:'Refine Trials',candidate:'Candidates / Slot',policy:'Ultimate Policy',ed60:'Equivalent 60s',actual60:'Actual First 60s',panel:'Final Panel',build:'Equipment Build',delta:'Gap to Best',connect:'Check Connection',start:'Start Scan',stop:'Stop',progress:'Scan Progress'}}
const t=k=>(zh.value?TEXT.zh:TEXT.en)[k]||k
const NAV=computed(()=>[['dictionary',t('dictionary')],['equipment',t('equipment')],['heroes',t('heroes')],['recommendation',t('recommendation')],['scanner',t('scanner')]])
function go(v){location.hash=`#/${v}`}
function toggleLang(){lang.value=zh.value?'en-US':'zh-CN';localStorage.setItem('eaia-language',lang.value)}
watch(lang, value => { document.documentElement.lang = value }, { immediate: true })
async function api(url,opt={}){const r=await fetch(url,opt);const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||`HTTP ${r.status}`);return d}
function feedback(problem = null, success = '') {
  error.value = problem?.message || problem || ''
  message.value = success
}
function post(url, body) {
  return api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
}

function watchStatus(sources, enabled, refresh, onError) {
  watch(sources, (_values, _previous, onCleanup) => {
    if (!enabled()) return
    const controller = new AbortController()
    let timer
    onCleanup(() => {
      controller.abort()
      clearTimeout(timer)
    })
    async function update() {
      let delay
      try {
        delay = await refresh(controller.signal)
      } catch (problem) {
        if (controller.signal.aborted) return
        onError(problem)
        delay = 2500
      }
      if (delay && !controller.signal.aborted) timer = setTimeout(update, delay)
    }
    update()
  }, { immediate: true, flush: 'sync' })
}
function clone(x){return JSON.parse(JSON.stringify(x))}
function cmp(a,b){const av=a??'',bv=b??'',an=Number(av),bn=Number(bv);if(av!==''&&bv!==''&&Number.isFinite(an)&&Number.isFinite(bn))return an-bn;return String(av).localeCompare(String(bv),zh.value?'zh-CN':'en',{numeric:true,sensitivity:'base'})}
  function sortState(state){return state?.value && typeof state.value==='object'?state.value:state}
  function toggleSort(state,key){const current=sortState(state);const next=current.key===key?{key,direction:current.direction==='asc'?'desc':'asc'}:{key,direction:'asc'};if(state?.value && typeof state.value==='object')state.value=next;else Object.assign(state,next)}
  function mark(state,key){const current=sortState(state);return current?.key!==key?'↕':current.direction==='asc'?'↑':'↓'}
function n(v,d=2){if(v===null||v===undefined||v==='')return '—';const x=Number(v);return Number.isFinite(x)?x.toLocaleString(zh.value?'zh-CN':'en-US',{maximumFractionDigits:d}):String(v)}
function pct(v){return v===null||v===undefined?'—':`${(Number(v)*100).toFixed(1).replace(/\.0$/,'')}%`}

// terminology
const termEntries=ref([]),zhToEn=computed(()=>new Map(termEntries.value.map(x=>[x['zh-CN'],x['en-US']]).filter(x=>x[0]&&x[1]))),enToZh=computed(()=>new Map(termEntries.value.map(x=>[x['en-US'],x['zh-CN']]).filter(x=>x[0]&&x[1])))
function term(v){if(v===null||v===undefined||v==='')return v;const s=String(v);return zh.value?(enToZh.value.get(s)||s):(zhToEn.value.get(s)||s)}
async function loadTerms(){try{const x=await api('/terms.json');termEntries.value=Object.values(x.terms||{})}catch{termEntries.value=[]}}
const STAT={ATK_FLAT:['攻击','ATK'],ATK_PCT:['攻击加成','ATK %'],HP_FLAT:['生命','HP'],HP_PCT:['生命加成','HP %'],DEF_FLAT:['防御','DEF'],DEF_PCT:['防御加成','DEF %'],CRIT_RATE:['暴击率','CRIT Rate'],CRIT_DMG:['暴击伤害','CRIT DMG'],ATK_SPEED:['攻击速度','ATK Speed'],RAGE_REGEN:['怒气回复','Rage Regen'],HEALING_EFFECT:['治疗效果','Healing Effect']}
const SLOT={weapon:['武器','Weapon'],armor:['护甲','Armor'],bracelet:['手镯','Bracelet'],necklace:['项链','Necklace'],ring:['戒指','Ring']}
const QUALITY={mythic_red:['神话','Mythic'],legendary_gold:['传奇','Legendary'],epic_purple:['史诗','Epic'],rare_blue:['稀有','Rare'],ancient_legendary_gold:['上古传说','Ancient Legendary'],ancient_mythic_red:['上古神话','Ancient Mythic']}
const PCT=new Set(['ATK_PCT','HP_PCT','DEF_PCT','CRIT_RATE','CRIT_DMG','RAGE_REGEN','HEALING_EFFECT'])
function pair(map,key,fallback){return map[key]?.[zh.value?0:1]||term(fallback)||key||'—'}
function statName(s){return pair(STAT,s?.stat_type,s?.stat_name)}
function statLabel(s){if(!s)return '—';const raw=s.stat_value??s.estimate_override;if(raw===null||raw===undefined)return statName(s);const x=Number(raw);return `${statName(s)} ${PCT.has(s.stat_type)?`${n(Math.abs(x)<=3?x*100:x,2)}%`:n(x,3)}`}

// generic game data CRUD
const resources=ref([]),resourceId=ref(''),resource=ref({fields:[],primary_keys:[],rows:[]}),resourceSort=ref({key:'',direction:'asc'}),resourceEditor=ref({open:false,mode:'create',form:{},key:{}})
const groups=computed(()=>{const m=new Map();for(const x of resources.value){if(!m.has(x.group))m.set(x.group,[]);m.get(x.group).push(x)}return [...m].map(([name,items])=>({name,items}))})
const resourceMeta=computed(()=>resources.value.find(x=>x.id===resourceId.value)||null),fields=computed(()=>resource.value.fields.filter(x=>!x.hide_in_table).slice(0,9))
const resourceRows=computed(()=>{let rows=resource.value.rows||[];const q=search.value.trim().toLowerCase();if(q)rows=rows.filter(r=>Object.values(r).some(v=>String(v??'').toLowerCase().includes(q)));const s=resourceSort.value;return s.key?[...rows].sort((a,b)=>cmp(a[s.key],b[s.key])*(s.direction==='asc'?1:-1)):rows})
let resourceRequest = 0
async function loadResource(id = resourceId.value) {
  const request = ++resourceRequest
  if (!id) return false
  const switching = resourceId.value !== id
  if (switching) {
    feedback()
    resource.value = { fields: [], primary_keys: [], rows: [] }
  }
  resourceId.value = id
  busy.value = true
  try {
    const data = await api(`/api/manage/resource/${encodeURIComponent(id)}`)
    if (request !== resourceRequest || view.value !== 'dictionary') return false
    resource.value = data
    if (switching || !resourceSort.value.key) {
      resourceSort.value = { key: data.primary_keys?.[0] || data.fields?.[0]?.name || '', direction: 'asc' }
    }
    return true
  } catch (problem) {
    if (request === resourceRequest && view.value === 'dictionary') feedback(problem)
    return false
  } finally {
    if (request === resourceRequest && view.value === 'dictionary') busy.value = false
  }
}
async function loadDictionary() {
  busy.value = true
  try {
    resources.value = await api('/api/manage/resources')
    if (view.value === 'dictionary') await loadResource(resourceId.value || 'sets')
  } catch (problem) {
    if (view.value === 'dictionary') {
      feedback(problem)
      busy.value = false
    }
  }
}
function openResource(mode,row=null){const form=mode==='create'?Object.fromEntries(resource.value.fields.map(f=>[f.name,f.type==='boolean'?false:''])):clone(row);const key={};for(const k of resource.value.primary_keys||[])key[k]=row?.[k];resourceEditor.value={open:true,mode,form,key}}
function resourceValues(){const out={};for(const f of resource.value.fields){let v=resourceEditor.value.form[f.name];if(f.type==='boolean')v=v?1:0;else if(f.type==='number'&&v!==''&&v!=null)v=Number(v);out[f.name]=v}return out}
async function saveResource(){try{const u=`/api/manage/resource/${encodeURIComponent(resourceId.value)}`;const opt={method:resourceEditor.value.mode==='create'?'POST':'PATCH',headers:{'Content-Type':'application/json'}};opt.body=JSON.stringify(resourceEditor.value.mode==='create'?{values:resourceValues()}:{key:resourceEditor.value.key,values:resourceValues()});await api(u,opt);resourceEditor.value.open=false;await loadResource();feedback(null,zh.value?'数据已保存。':'Data saved.')}catch(e){feedback(e)}}
async function delResource(row){if(!confirm(zh.value?'确认删除这条记录？':'Delete this record?'))return;const key={};for(const k of resource.value.primary_keys||[])key[k]=row[k];try{await api(`/api/manage/resource/${encodeURIComponent(resourceId.value)}`,{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({key})});await loadResource()}catch(e){feedback(e)}}
function cell(v,f){if(v===null||v===undefined||v==='')return '—';if(f?.type==='boolean')return Number(v)?(zh.value?'是':'Yes'):(zh.value?'否':'No');return typeof v==='number'?n(v,4):term(v)}

// equipment CRUD
const catalog=ref({}),equipment=ref([]),equipmentSort=ref({key:'_seq',direction:'asc'}),equipmentPage=ref(1),equipmentSlotFilter=ref('all'),equipmentSetFilter=ref('all'),equipmentStatusFilter=ref('all'),equipmentTraitFilter=ref('all'),equipmentEditor=ref({open:false,mode:'create',original:null,seq:null,form:null}),buildAvailabilityBusy=ref(false),resetAvailabilityBusy=ref(false),clearEquipmentBusy=ref(false)
const cat=k=>catalog.value?.[k]||[],slotOptions=computed(()=>cat('equipment_slots')),setOptions=computed(()=>cat('sets').filter(x=>x.active!==0)),qualityOptions=computed(()=>cat('gear_qualities')),statOptions=computed(()=>cat('stat_definitions').filter(x=>x.active!==0)),rollOptions=computed(()=>cat('stat_roll_grades'))
function mainStat(r){return r.stats?.find(x=>Number(x.stat_index)===0||x.stat_source==='main')||null}function subStats(r){const m=mainStat(r);return(r.stats||[]).filter(x=>x!==m).sort((a,b)=>Number(a.stat_index)-Number(b.stat_index))}
function slotName(r){return pair(SLOT,r.slot_id,r.slot_name)}function qualityName(r){return pair(QUALITY,r.quality_id,r.quality_name)}
function hasExclusiveTrait(row) {
  return Boolean(row?.exclusive_kind || row?.team_exclusive_name || row?.exclusive_target)
}
function hasMutationTrait(row) {
  return Boolean(row?.is_variant || row?.mutation_effect_name)
}
function hasEquipmentTraits(row) {
  return hasExclusiveTrait(row) || hasMutationTrait(row)
}
function exclusiveKindLabel(row) {
  return {
    hero: zh.value ? '英雄专属' : 'Hero Exclusive',
    faction: zh.value ? '阵营专属' : 'Faction Exclusive',
    unknown: zh.value ? '专属' : 'Exclusive',
  }[row?.exclusive_kind] || (zh.value ? '专属' : 'Exclusive')
}
function exclusiveLabel(row) {
  if (!hasExclusiveTrait(row)) return ''
  return [exclusiveKindLabel(row), term(row.team_exclusive_name || row.exclusive_target)].filter(Boolean).join(' · ')
}
function variantLabel(row) {
  if (!hasMutationTrait(row)) return ''
  const effect = term(row.mutation_effect_name)
  return effect
    ? [zh.value ? '异化词条' : 'Mutation', effect].join(' · ')
    : (zh.value ? '异化词条 · 待补录' : 'Mutation · Pending')
}
function eqSortVal(r, k) {
  if (k === 'slot') return slotName(r)
  if (k === 'set') return term(r.set_name)
  if (k === 'quality') return qualityName(r)
  if (k === 'trait') return [exclusiveLabel(r), variantLabel(r)].filter(Boolean).join(' ')
  if (k === 'main') return statLabel(mainStat(r))
  if (k === 'sub') return subStats(r).map(statLabel).join(' ')
  return r[k]
}
const equipmentStatusOptions=computed(()=>[
  {value:'all',label:zh.value?'全部状态':'All statuses'},
  {value:'available',label:zh.value?'可参与配装':'Available for builds'},
  {value:'unavailable',label:zh.value?'不参与配装':'Excluded from builds'},
  {value:'locked',label:zh.value?'已锁定':'Locked'},
  {value:'unlocked',label:zh.value?'未锁定':'Unlocked'},
])
const equipmentTraitOptions=computed(()=>[
  {value:'all',label:zh.value?'全部特性':'All traits'},
  {value:'exclusive',label:zh.value?'含专属':'Exclusive'},
  {value:'mutation',label:zh.value?'含异化词条':'Mutation'},
  {value:'normal',label:zh.value?'无特殊特性':'No traits'},
])
const equipmentRows=computed(()=>{
  let rows=equipment.value
  rows=rows.filter(r=>{
    if(equipmentSlotFilter.value!=='all'&&r.slot_id!==equipmentSlotFilter.value)return false
    if(equipmentSetFilter.value!=='all'&&r.set_id!==equipmentSetFilter.value)return false
    if(equipmentTraitFilter.value==='exclusive'&&!hasExclusiveTrait(r))return false
    if(equipmentTraitFilter.value==='mutation'&&!hasMutationTrait(r))return false
    if(equipmentTraitFilter.value==='normal'&&hasEquipmentTraits(r))return false
    if(equipmentStatusFilter.value==='available'&&!Boolean(r.available))return false
    if(equipmentStatusFilter.value==='unavailable'&&Boolean(r.available))return false
    if(equipmentStatusFilter.value==='locked'&&!Boolean(r.locked))return false
    if(equipmentStatusFilter.value==='unlocked'&&Boolean(r.locked))return false
    return true
  })
  const q=search.value.trim().toLowerCase()
  if(q)rows=rows.filter(r=>[
    slotName(r),term(r.set_name),qualityName(r),exclusiveLabel(r),variantLabel(r),
    r.team_exclusive_name,r.mutation_effect_name,r.notes,
    ...(r.stats||[]).flatMap(s=>[statName(s),s.stat_value]),
  ].some(v=>String(v??'').toLowerCase().includes(q)))
  const s=equipmentSort.value
  return [...rows].sort((a,b)=>cmp(eqSortVal(a,s.key),eqSortVal(b,s.key))*(s.direction==='asc'?1:-1))
})
const equipmentPageCount=computed(()=>Math.max(1,Math.ceil(equipmentRows.value.length/100)))
const equipmentPageRows=computed(()=>equipmentRows.value.slice((equipmentPage.value-1)*100,equipmentPage.value*100))
watch([search,equipmentSort,equipmentSlotFilter,equipmentSetFilter,equipmentStatusFilter,equipmentTraitFilter],()=>{equipmentPage.value=1})
let inventoryRequest = 0
async function loadEquipment({ includeCatalog = view.value === 'equipment', background = false } = {}) {
  const request = ++inventoryRequest
  const page = view.value
  if (!background) busy.value = true
  try {
    const [equipmentData, catalogData] = await Promise.all([
      api('/api/manage/equipment'),
      includeCatalog ? api('/api/catalog') : null,
    ])
    if (request !== inventoryRequest) return false
    if (catalogData) catalog.value = augmentedCatalog(catalogData)
    equipment.value = (equipmentData.rows || []).map((row, index) => ({ ...row, _seq: index + 1 }))
    return true
  } catch (problem) {
    if (request === inventoryRequest && view.value === page) feedback(problem)
    return false
  } finally {
    if (request === inventoryRequest && view.value === page) busy.value = false
  }
}
watch(equipmentPageCount, count => { equipmentPage.value = Math.min(count, equipmentPage.value) })
function hiddenId(){return `UI_${globalThis.crypto?.randomUUID?crypto.randomUUID().replaceAll('-',''):`${Date.now()}_${Math.random().toString(16).slice(2)}`}`}
function blankStats(){return Array.from({length:5},(_,i)=>({stat_index:i,stat_source:i===0?'main':'sub',stat_type:'',stat_value:'',unlock_level:0,is_unlocked:true,roll_grade_id:'',estimate_override:'',value_confidence:1,notes:''}))}
function blankEquipment(){return{item_id:hiddenId(),slot_id:slotOptions.value[0]?.slot_id||'weapon',set_id:setOptions.value[0]?.set_id||'',quality_id:qualityOptions.value[0]?.quality_id||'mythic_red',enhancement_level:16,locked:false,available:true,is_ancient:false,notes:'',source:'manual',stats:blankStats()}}
function openEquipment(mode, row = null) {
  if (savingEquipment.value) return
  const form = row ? clone(row) : blankEquipment()
  if (row) {
    form.locked = Boolean(form.locked)
    form.available = Boolean(form.available)
    form.is_ancient = Boolean(form.is_ancient)
    const byIndex = new Map(form.stats.map(stat => [Number(stat.stat_index), stat]))
    form.stats = blankStats().map(stat => ({ ...stat, ...byIndex.get(stat.stat_index) }))
  }
  equipmentEditorError.value = ''
  equipmentEditor.value = { open: true, mode, original: row?.item_id, seq: row?._seq, form }
}
const statNumber = value => value === '' || value == null ? null : Number(value)
function eqPayload(form = equipmentEditor.value.form) {
  const values = clone(form)
  values.enhancement_level = Number(values.enhancement_level || 0)
  if (BASE_QUALITY_IDS.has(values.quality_id)) values.is_ancient = false
  values.stats = values.stats.filter(stat => stat.stat_type).map(stat => ({
    ...stat,
    stat_value: statNumber(stat.stat_value),
    estimate_override: statNumber(stat.estimate_override),
    unlock_level: Number(stat.unlock_level || 0),
    value_confidence: statNumber(stat.value_confidence) ?? 1,
  }))
  return values
}
const savingEquipment = ref(false)
const equipmentEditorError = ref('')
const availabilityPending = ref(new Set())
async function saveEquipment() {
  if (savingEquipment.value) return
  savingEquipment.value = true
  equipmentEditorError.value = ''
  try {
    const method = equipmentEditor.value.mode === 'create' ? 'POST' : 'PATCH'
    const body = { values: eqPayload() }
    if (method === 'PATCH') body.original_item_id = equipmentEditor.value.original
    await api('/api/manage/equipment', { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    equipmentEditor.value.open = false
    if (await loadEquipment()) feedback(null, zh.value ? '装备已保存。' : 'Equipment saved.')
  } catch (problem) {
    equipmentEditorError.value = problem.message
  } finally {
    savingEquipment.value = false
  }
}
async function toggleEquipmentAvailability(row) {
  if (availabilityPending.value.has(row.item_id)) return
  availabilityPending.value.add(row.item_id)
  try {
    const state = await post('/api/manage/equipment/availability', { item_ids: [row.item_id], available: !Boolean(row.available) })
    if (await loadEquipment({ includeCatalog: false, background: true })) {
      feedback(null, state.available
        ? (zh.value ? '装备已纳入配装。' : 'Equipment included in builds.')
        : (zh.value ? '装备已排除出配装。' : 'Equipment excluded from builds.'))
    }
  } catch (problem) {
    feedback(problem)
  } finally {
    availabilityPending.value.delete(row.item_id)
  }
}
async function cancelSelectedBuild(){const itemIds=[...new Set(selectedBuild.value?.item_ids||[])].filter(id=>equipment.value.some(row=>row.item_id===id));if(!itemIds.length){feedback(new Error(zh.value?'当前配装中的装备均不在装备库中。':'None of the build equipment exists in the inventory.'));return}if(!confirm(zh.value?'确认将当前配装中的装备设为不参与配装？':'Exclude all equipment in this build from future recommendations?'))return;buildAvailabilityBusy.value=true;try{await api('/api/manage/equipment/availability',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_ids:itemIds,available:false})});selectedBuild.value=null;await loadEquipment();feedback(null,zh.value?`${itemIds.length} 件装备已取消配装。`:`${itemIds.length} build items excluded.`)}catch(e){feedback(e)}finally{buildAvailabilityBusy.value=false}}
async function resetAllEquipmentAvailability(){if(!confirm(zh.value?'确认将所有装备重置为可参与配装？':'Make all equipment available for builds again?'))return;resetAvailabilityBusy.value=true;try{await api('/api/manage/equipment/reset-availability',{method:'POST'});await loadEquipment();feedback(null,zh.value?'所有装备已重置为可参与配装。':'All equipment is available for builds again.')}catch(e){feedback(e)}finally{resetAvailabilityBusy.value=false}}
async function clearAllEquipment(){const count=equipment.value.length;if(!count)return;if(!confirm(zh.value?`确认清空全部 ${count} 件已有装备？此操作无法撤销。`:`Clear all ${count} equipment items? This cannot be undone.`))return;clearEquipmentBusy.value=true;try{const result=await api('/api/manage/equipment/all',{method:'DELETE'});selectedBuild.value=null;await loadEquipment();feedback(null,zh.value?`已清空 ${result.deleted_count} 件装备。`:`Cleared ${result.deleted_count} equipment items.`)}catch(e){feedback(e)}finally{clearEquipmentBusy.value=false}}
async function delEquipment(row){if(!confirm(zh.value?`确认删除序号 ${row._seq} 的装备？`:`Delete equipment #${row._seq}?`))return;try{await api('/api/manage/equipment',{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_id:row.item_id})});await loadEquipment()}catch(e){feedback(e)}}
const seqOf=id=>equipment.value.find(x=>x.item_id===id)?._seq||'?'

// hero codex + upload
const heroPayload=ref({heroes:[],skills:[]}),heroSearch=ref(''),role=ref('all'),faction=ref('all'),heroProfileFilter=ref('all'),heroKey=ref('SUN_WUKONG'),fileInput=ref(null),heroVisibleLimit=ref(120)
const HERO_CATEGORY_OPTIONS=['output','tank','healing','support']
const HERO_CATEGORY_LABELS={zh:{output:'输出',tank:'坦克',healing:'治疗',support:'辅助'},en:{output:'Output',tank:'Tank',healing:'Healing',support:'Support'}}
const HERO_QUALITY_LABELS={1:{zh:'普通',en:'Common'},2:{zh:'精英',en:'Uncommon'},3:{zh:'稀有',en:'Rare'},4:{zh:'史诗',en:'Epic'},5:{zh:'传说',en:'Legendary'}}
function factions(v){return String(v||'').split(/[\/、,，]/).map(x=>x.trim()).filter(Boolean)}
const heroSkillsByKey=computed(()=>{const map=new Map();for(const skill of heroPayload.value.skills||[]){const key=String(skill.hero_key||'');if(!map.has(key))map.set(key,[]);map.get(key).push(skill)}return map})
const heroes=computed(()=>{const prepared=heroPayload.value.heroes.map(h=>({...h,skills:heroSkillsByKey.value.get(h.hero_key)||[]}));const coreNames=new Set(prepared.filter(h=>h.hero_core_available).map(h=>String(h.hero_name||'').trim()));return prepared.filter(h=>h.hero_core_available||!coreNames.has(String(h.hero_name||'').trim())).sort((a,b)=>String(a.hero_name).localeCompare(String(b.hero_name),'zh-CN'))})
const roles=computed(()=>[...new Set(heroes.value.map(x=>x.role).filter(Boolean))].sort((a,b)=>String(a).localeCompare(String(b),'zh-CN')))
const factionOptions=computed(()=>[...new Set(heroes.value.flatMap(x=>factions(x.faction)))].sort((a,b)=>String(a).localeCompare(String(b),'zh-CN')))
const coreHeroes=computed(()=>heroes.value.filter(x=>x.hero_core_available))
function heroCategory(h){
  const explicit=String(h?.recommendation_profile?.category||'').toLowerCase()
  if(HERO_CATEGORY_OPTIONS.includes(explicit))return explicit
  const roleText=String(h?.role||'')
  if(/医师|治疗|healer|medic/.test(roleText))return 'healing'
  if(/守护者|坦克|guardian|defender|tank/.test(roleText))return 'tank'
  if(/战术大师|辅助|tactician|support/.test(roleText))return 'support'
  return 'output'
}
function heroCategoryLabel(value){return (HERO_CATEGORY_LABELS[zh.value?'zh':'en']||{})[value]||value||'—'}
function qualityLabel(value){const row=HERO_QUALITY_LABELS[Number(value)];return row?(zh.value?row.zh:row.en):''}
function damageTypeLabel(value){const v=String(value||'').toLowerCase();const map={physical:{zh:'物理',en:'Physical'},magic:{zh:'魔法',en:'Magic'},true:{zh:'真实',en:'True'},normal:{zh:'物理',en:'Physical'},piercing:{zh:'穿刺物理',en:'Piercing'}};return (map[v]||{})[zh.value?'zh':'en']||term(value)||'—'}
const filteredHeroes=computed(()=>{const q=heroSearch.value.trim().toLowerCase();return heroes.value.filter(h=>{const category=heroCategory(h);const skillText=(h.skills||[]).map(s=>`${s.skill_name||''} ${s.description||''}`).join(' ');const searchText=[h.hero_name,h.title,h.role,h.faction,h.mechanic_summary,h.hero_key,category,heroCategoryLabel(category),skillText].join(' ').toLowerCase();return(!q||searchText.includes(q))&&(role.value==='all'||h.role===role.value)&&(faction.value==='all'||factions(h.faction).includes(faction.value))&&(heroProfileFilter.value==='all'||category===heroProfileFilter.value)})})
const visibleHeroes=computed(()=>filteredHeroes.value.slice(0,heroVisibleLimit.value))
watch([heroSearch,role,faction,heroProfileFilter],()=>{heroVisibleLimit.value=120})
const selectedHero=computed(()=>heroes.value.find(x=>x.hero_key===heroKey.value)||filteredHeroes.value[0]||null)
const selectedHeroes = ref([]), addHero = ref(''), teamMode = ref('priority'), priorityProtection = ref('standard')
const teamTargetDef = ref(0), teamEnemies = ref(1), teamTrials = ref(16), teamCandidates = ref(5), teamCandidatePool = ref(24)
const teamHeroTypes = [
  { value: 'output', labelZh: '输出', labelEn: 'Output' },
  { value: 'tank', labelZh: '坦克', labelEn: 'Tank' },
  { value: 'healing', labelZh: '治疗', labelEn: 'Healer' },
  { value: 'support', labelZh: '辅助', labelEn: 'Support' },
]
const teamTypeAliases = { output: 'output', damage: 'output', dps: 'output', tank: 'tank', defense: 'tank', defender: 'tank', healing: 'healing', healer: 'healing', heal: 'healing', support: 'support', buff: 'support', utility: 'support' }
let initializedTeam = false
function teamHeroType(hero) {
  const role = String(hero?.role || '').toLowerCase()
  if (/医师|治疗|奶妈|healer|medic/.test(role)) return 'healing'
  if (/守护者|坦克|tank|guardian|defender/.test(role)) return 'tank'
  if (/战术家|辅助|support|tactician/.test(role)) return 'support'
  const raw = String(hero?.recommendation_profile?.category || '').trim().toLowerCase()
  return teamTypeAliases[raw] || 'output'
}
function teamHeroTypeLabel(value) {
  const item = teamHeroTypes.find(row => row.value === value)
  return item ? (zh.value ? item.labelZh : item.labelEn) : value
}
function isOutputHero(hero) { return teamHeroType(hero) === 'output' }
const teamHeroes=computed(()=>heroes.value.filter(hero=>hero.hero_core_available).sort((a,b)=>String(a.hero_name||'').localeCompare(String(b.hero_name||''),'zh-CN')))
const outputHeroes=computed(()=>teamHeroes.value.filter(isOutputHero))
const selectedRows=computed(()=>selectedHeroes.value.map(id=>teamHeroes.value.find(hero=>hero.hero_core_id===id)).filter(Boolean))
const selectableTeamHeroes=computed(()=>teamMode.value==='priority' ? teamHeroes.value : outputHeroes.value)
const availableHeroes=computed(()=>selectableTeamHeroes.value.filter(hero=>!selectedHeroes.value.includes(hero.hero_core_id)))
const selectedTeamGroups=computed(()=>teamHeroTypes.map(type=>(
  { ...type, heroes: selectedRows.value.filter(hero => teamHeroType(hero) === type.value) }
)).filter(group => group.heroes.length))
const equipmentMap=computed(()=>new Map(equipment.value.map((row,index)=>[row.item_id,{...row,_seq:index+1}])))
let heroesRequest = 0
async function loadHeroes() {
  const request = ++heroesRequest
  const page = view.value
  busy.value = true
  try {
    const data = await api('/api/heroes')
    if (request !== heroesRequest) return false
    heroPayload.value = data
    if (!heroes.value.some(hero => hero.hero_key === heroKey.value)) heroKey.value = heroes.value[0]?.hero_key || ''
    return true
  } catch (problem) {
    if (request === heroesRequest && view.value === page) feedback(problem)
    return false
  } finally {
    if (request === heroesRequest && view.value === page) busy.value = false
  }
}
const heroCoreDetail=ref(null),heroCoreDetailLoading=ref(false),heroCoreDetailError=ref('')
let heroCoreDetailRequest=0
async function loadHeroCoreDetail(heroId){
  if(!heroId){heroCoreDetail.value=null;heroCoreDetailError.value='';return}
  const request=++heroCoreDetailRequest
  heroCoreDetailLoading.value=true;heroCoreDetailError.value=''
  try{
    const detail=await api(`/api/hero-cores/${encodeURIComponent(heroId)}`)
    if(request!==heroCoreDetailRequest)return
    heroCoreDetail.value=detail
  }catch(problem){
    if(request!==heroCoreDetailRequest)return
    heroCoreDetail.value=null;heroCoreDetailError.value=problem?.message||String(problem)
  }finally{
    if(request===heroCoreDetailRequest)heroCoreDetailLoading.value=false
  }
}
watch(
  () => [view.value, selectedHero.value?.hero_core_id || selectedHero.value?.hero_key, selectedHero.value?.hero_core_available],
  ([currentView, heroId, available]) => {
    if(currentView==='heroes'&&available&&heroId) loadHeroCoreDetail(heroId)
    else {heroCoreDetailRequest++;heroCoreDetail.value=null;heroCoreDetailError.value='';heroCoreDetailLoading.value=false}
  },
  {immediate:true}
)
const heroDetailCodex=computed(()=>heroCoreDetail.value?.codex||{})
const heroAwakenings=computed(()=>Array.isArray(heroDetailCodex.value.awakenings)?heroDetailCodex.value.awakenings:[])
const heroValidation=computed(()=>{const rows=heroCoreDetail.value?.validation_required||selectedHero.value?.validation_required||[];return Array.isArray(rows)?rows:[]})
const heroAssumptions=computed(()=>{const rows=heroCoreDetail.value?.assumptions||[];return Array.isArray(rows)?rows:[]})
const heroSources=computed(()=>{const rows=heroCoreDetail.value?.sources||[];return Array.isArray(rows)?rows:[]})
const heroMeta=computed(()=>heroDetailCodex.value.metadata||{})
const heroCoreVersion=computed(()=>heroCoreDetail.value?.core_version||selectedHero.value?.data_version||'')
const heroGameVersion=computed(()=>heroCoreDetail.value?.game_version||selectedHero.value?.source_date||'')
const isAutoCore=computed(()=>String(heroCoreVersion.value||'').includes('auto'))
const heroModelLabel=computed(()=>isAutoCore.value?(zh.value?'HeroCore · 自动生成模型':'HeroCore · Auto model'):(selectedHero.value?.hero_core_available?(zh.value?'HeroCore · 手工校准模型':'HeroCore · Curated model'):'Codex'))
const heroValidationCount=computed(()=>heroValidation.value.length)
const heroQualityText=computed(()=>qualityLabel(heroMeta.value?.quality))
function heroStats(h){const b=h?.base_stats||{},r=h?.resources?.rage||{};return [[zh.value?'基础攻击':'Base ATK',b.atk],[zh.value?'基础生命':'Base HP',b.hp],[zh.value?'基础防御':'Base DEF',b.def],[zh.value?'基础魔抗':'Base MRES',b.mres],[zh.value?'基础暴击率':'Base CRIT',b.crit_rate,'pct'],[zh.value?'基础暴伤':'Base CRIT DMG',b.crit_dmg,'pct'],[zh.value?'基础攻速':'Base ATK SPD',b.atk_speed],[zh.value?'攻击间隔':'Attack Interval',b.attack_interval,'sec'],[zh.value?'初始 / 上限怒气':'Initial / Max Rage',r.initial!=null||r.max!=null?`${n(r.initial,0)} / ${n(r.max,0)}`:null],[zh.value?'自然回怒':'Rage Regen',r.auto_per_second!=null?`${n(r.auto_per_second,2)} /s`:null]]}
function heroStatVal(x){return x[1]===null||x[1]===undefined?'—':x[2]==='pct'?pct(x[1]):x[2]==='sec'?`${n(x[1],2)} s`:n(x[1],2)}
const selectedHeroAttributes=computed(()=>{
  const attrs=heroDetailCodex.value.attributes
  if(Array.isArray(attrs)&&attrs.length)return attrs.map(a=>({name:a.name||a.id||'',value:a.value,unit:a.unit||''}))
  return heroStats(selectedHero.value).map(([name,value,unit])=>({name,value,unit:unit||''}))
})
function attributeDisplay(attr){
  const value=attr?.value
  if(value===null||value===undefined||value==='')return '—'
  const unit=String(attr?.unit||'')
  if(unit==='ratio'||unit==='pct')return pct(value)
  if(unit==='second')return `${n(value,2)} s`
  if(unit==='rage_per_second')return `${n(value,2)} /s`
  if(unit==='rage_per_attack')return `${n(value,2)} /${zh.value?'次':'hit'}`
  if(unit==='rage_per_hit')return `${n(value,2)} /${zh.value?'次':'hit'}`
  return n(value,2)
}
function skillValues(skill){let values=skill?.value_json??skill?.values??{};if(typeof values==='string'){try{values=JSON.parse(values)}catch{return {}}}return values&&typeof values==='object'&&!Array.isArray(values)?values:{}}
function skillRelated(skill){const values=skillValues(skill);return Array.isArray(values.related_effects)?values.related_effects:[]}
function skillMetaItems(skill){
  const values=skillValues(skill),items=[]
  if(skill?.coefficient!==null&&skill?.coefficient!==undefined)items.push(`${zh.value?'倍率':'Coef'} ${pct(skill.coefficient)}`)
  if(skill?.target_cap!==null&&skill?.target_cap!==undefined)items.push(`${zh.value?'目标':'Target'} ${skill.target_cap}`)
  if(skill?.duration!==null&&skill?.duration!==undefined&&Number(skill.duration)>0)items.push(`${zh.value?'持续':'Dur'} ${n(skill.duration,2)} s`)
  if(values.hit_count)items.push(`${zh.value?'段数':'Hits'} ${values.hit_count}`)
  if(values.hit_interval)items.push(`${zh.value?'间隔':'Interval'} ${n(values.hit_interval,2)} s`)
  if(values.cooldown)items.push(`${zh.value?'冷却':'CD'} ${n(values.cooldown,2)} s`)
  if(values.rage_cost)items.push(`${zh.value?'怒气消耗':'Rage Cost'} ${n(values.rage_cost,0)}`)
  if(values.initial_rage)items.push(`${zh.value?'初始怒气':'Initial Rage'} ${n(values.initial_rage,0)}`)
  return items
}
function skillTypeLabel(value){const map={basic:{zh:'普攻',en:'Basic'},ultimate:{zh:'终结技',en:'Ultimate'},skill:{zh:'自动技能',en:'Auto'},passive:{zh:'被动',en:'Passive'},deploy:{zh:'部署',en:'Deploy'},lord:{zh:'领主',en:'Lord'},bond:{zh:'羁绊',en:'Bond'}};return (map[String(value||'').toLowerCase()]||{})[zh.value?'zh':'en']||value||'—'}
function profileStatLabel(value){const key=String(value||'').toUpperCase(),map={ATK:{zh:'攻击力',en:'ATK'},HP:{zh:'生命值',en:'HP'},DEF:{zh:'防御力',en:'DEF'},RAGE_REGEN:{zh:'怒气回复',en:'Rage Regen'}};return (map[key]||{})[zh.value?'zh':'en']||value||'—'}
function sourceLabel(kind){const map={cn_client_stats:{zh:'国服客户端数值',en:'CN client stats'},cn_official_directory:{zh:'国服官方图鉴目录',en:'CN official directory'},wornuts_zh:{zh:'worNuts 中文资料',en:'worNuts ZH'},official_taptap_archive:{zh:'TapTap 官方档案',en:'Official TapTap archive'}};return (map[String(kind||'')]||{})[zh.value?'zh':'en']||kind||'Source'}
function formatSourceDate(value){return String(value||'').replace('T',' ').slice(0,16)}
function downloadTemplate(){const a=document.createElement('a');a.href='/data/hero_core_template_v2.json';a.download='eaia_hero_core_template_v2.json';a.click()}
async function uploadHero(e){const f=e.target.files?.[0];e.target.value='';if(!f)return;try{const core=JSON.parse(await f.text());if(!core?.hero?.base_stats)throw new Error(zh.value?'文件必须包含 hero.base_stats。':'File must include hero.base_stats.');if(!core?.skills)throw new Error(zh.value?'文件必须包含 skills。':'File must include skills.');const r=await api('/api/hero-core/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({core})});heroKey.value=r.hero_core_id;await loadHeroes();await loadHeroCoreDetail(r.hero_core_id);feedback(null,zh.value?`${r.hero_name} 已导入。`:`${r.hero_name} imported.`)}catch(x){feedback(x)}}

function initializeRecommendation() {
  if (!coreHeroes.value.some(hero => hero.hero_core_id === recHero.value)) {
    recHero.value = coreHeroes.value[0]?.hero_core_id || ''
  }
  if (!initializedTeam && outputHeroes.value.length >= 2) {
    selectedHeroes.value = outputHeroes.value.slice(0, 2).map(hero => hero.hero_core_id)
    initializedTeam = true
  }
  addHero.value = availableHeroes.value[0]?.hero_core_id || ''
}
function addSelectedHero(){if(!addHero.value||selectedHeroes.value.includes(addHero.value))return;selectedHeroes.value.push(addHero.value);addHero.value=availableHeroes.value[0]?.hero_core_id||''}
function removeHero(heroId){const index=selectedHeroes.value.indexOf(heroId);if(index<0)return;selectedHeroes.value.splice(index,1);addHero.value=availableHeroes.value[0]?.hero_core_id||''}
function moveHero(heroId,delta){
  const index=selectedHeroes.value.indexOf(heroId)
  if(index<0)return
  if(teamMode.value!=='priority'){const next=index+delta;if(next<0||next>=selectedHeroes.value.length)return;const copy=[...selectedHeroes.value];[copy[index],copy[next]]=[copy[next],copy[index]];selectedHeroes.value=copy;return}
  const type=teamHeroType(teamHeroes.value.find(hero=>hero.hero_core_id===heroId))
  const group=selectedHeroes.value.map((id,idx)=>({id,idx})).filter(row=>teamHeroType(teamHeroes.value.find(hero=>hero.hero_core_id===row.id))===type)
  const position=group.findIndex(row=>row.id===heroId), target=group[position+delta]
  if(position<0||!target)return
  const copy=[...selectedHeroes.value]
  ;[copy[group[position].idx],copy[target.idx]]=[copy[target.idx],copy[group[position].idx]]
  selectedHeroes.value=copy
}
function teamPriorityPayload(){
  const priorities={}
  for(const group of selectedTeamGroups.value) priorities[group.value]=group.heroes.map(hero=>hero.hero_core_id)
  return { hero_priorities: priorities, priority_protection: priorityProtection.value }
}
watch(teamMode, mode => {
  if (mode !== 'priority' && selectedRows.value.some(hero => !isOutputHero(hero))) {
    selectedHeroes.value = selectedRows.value.filter(isOutputHero).map(hero => hero.hero_core_id)
  }
  if (!availableHeroes.value.some(hero => hero.hero_core_id === addHero.value)) {
    addHero.value = availableHeroes.value[0]?.hero_core_id || ''
  }
})
function teamGearLabel(itemId, build) {
  const row = equipmentMap.value.get(itemId)
  const final = build?.final_set_states?.find(item => item.item_id === itemId)
  const setName = term(final?.set_name || row?.set_name) || row?.set_id
  return [row ? `#${row._seq}` : itemId, setName].filter(Boolean).join(' · ')
}
function teamSetLabel(build, slots) {
  const sets = (build.final_set_states || []).filter(item => slots.includes(item.slot))
  return [...new Set(sets.map(item => term(item.set_name) || item.set_id))].join(' + ') || '—'
}

// HeroCore recommendation
const recommendationMode = ref('single')
const recHero = ref('SUN_WUKONG'), recPolicy = ref(''), recCore = ref(null), recCoreLoading = ref(false)
const recDef = ref(0), recEnemies = ref(1), recTop = ref(5), recTrials = ref(32), recCandidates = ref(5)
const recSort = ref({ key: 'rank', direction: 'asc' }), selectedBuild = ref(null)
const recJobs = ref([]), recPollError = ref(''), recActionError = ref('')
const recRevision = ref(0), recSubmitting = ref(false), cancellingJob = ref('')
const selectedJobs = ref({ single: '', team: '' })
const loadedResult = ref(null)
const supportModes = { manual: 'manual_priority', auto: 'auto_utility' }
const supportMode = ref(localStorage.getItem('eaia-support-recommendation-mode') === supportModes.auto ? supportModes.auto : supportModes.manual)
watch(supportMode, value => localStorage.setItem('eaia-support-recommendation-mode', value))
const globalBonuses = ref({ attack_pct: 14, hp_pct: 27, rage_recovery_efficiency: 40, crit_dmg: 14, atk_speed: 27, healing_effect: 14 })
const globalBonusesLoading = ref(false), globalBonusesSaving = ref(false), globalBonusesDirty = ref(false)
const globalBonusPercentFields = ['attack_pct', 'hp_pct', 'rage_recovery_efficiency', 'crit_dmg', 'healing_effect']
function applyGlobalBonusPayload(payload) {
  const values = payload?.values || payload || {}
  const next = { atk_speed: Number(values.atk_speed || 0) }
  for (const field of globalBonusPercentFields) next[field] = Number((Number(values[field] || 0) * 100).toFixed(4))
  globalBonuses.value = next
  globalBonusesDirty.value = false
}
function globalBonusRequestValues() {
  const values = { atk_speed: Number(globalBonuses.value.atk_speed || 0) }
  for (const field of globalBonusPercentFields) values[field] = Number(globalBonuses.value[field] || 0) / 100
  return values
}
async function loadGlobalBonuses() {
  globalBonusesLoading.value = true
  try {
    applyGlobalBonusPayload(await api('/api/global-bonuses'))
  } catch (problem) {
    feedback(problem)
  } finally {
    globalBonusesLoading.value = false
  }
}
async function saveGlobalBonuses(silent = false) {
  if (globalBonusesSaving.value) return false
  globalBonusesSaving.value = true
  try {
    applyGlobalBonusPayload(await api('/api/global-bonuses', {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ values: globalBonusRequestValues() }),
    }))
    if (!silent) feedback(null, zh.value ? '万神殿全局加成已保存。' : 'Global Pantheon bonuses saved.')
    return true
  } catch (problem) {
    feedback(problem)
    return false
  } finally {
    globalBonusesSaving.value = false
  }
}
const supportHero = computed(() => {
  const category = String(recCore.value?.recommendation_profile?.category || recCore.value?.hero?.equipment_category || '').trim().toLowerCase()
  if (category) return category === 'support' || category === 'buff'
  const role = String(recCore.value?.hero?.role || '').trim().toLowerCase()
  return ['战术大师', 'support', 'tactician', 'tactical master'].includes(role)
})
const policies = computed(() => Object.entries(recCore.value?.policies || {}).map(([value, policy]) => ({ value, label: policy.label || value })))
const activeJob = job => ['queued', 'starting', 'screening', 'refining'].includes(job?.status)
const jobMode = job => job.mode || (job.result?.team ? 'team' : 'single')
const selectedJobId = computed(() => selectedJobs.value[recommendationMode.value])
const recSelectedJob = computed(() => recJobs.value.find(job => job.id === selectedJobId.value))
const recResult = computed(() => loadedResult.value?.id === selectedJobId.value ? loadedResult.value.result : null)
const recPanelBusy = computed(() => activeJob(recSelectedJob.value))
const recResultLoading = computed(() => recSelectedJob.value?.status === 'completed' && loadedResult.value?.id !== selectedJobId.value)
const scanInventoryView = () => ['equipment', 'recommendation'].includes(view.value)

watch([view, recHero], async ([page, hero], _, onCleanup) => {
  if (page !== 'recommendation' || !hero) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  recCoreLoading.value = true
  recCore.value = null
  recPolicy.value = ''
  try {
    const core = await api(`/api/hero-cores/${encodeURIComponent(hero)}`, { signal: controller.signal })
    if (controller.signal.aborted) return
    recCore.value = core
    recPolicy.value = core.default_policy || policies.value[0]?.value || ''
  } catch (problem) {
    if (!controller.signal.aborted) feedback(problem)
  } finally {
    if (!controller.signal.aborted) recCoreLoading.value = false
  }
}, { immediate: true })

watchStatus(
  [view, selectedJobId, recRevision],
  () => view.value === 'recommendation',
  async signal => {
    const requestedId = selectedJobId.value
    const includeResult = requestedId && loadedResult.value?.id !== requestedId
    const query = includeResult ? `?job_id=${encodeURIComponent(requestedId)}` : ''
    const state = await api(`/api/hero-core/recommend/status${query}`, { signal })
    if (signal.aborted) return
    recPollError.value = ''
    recJobs.value = state.jobs || []
    if (!requestedId) {
      const latest = recJobs.value.findLast(job => jobMode(job) === recommendationMode.value)
      if (latest) selectedJobs.value[recommendationMode.value] = latest.id
      if (signal.aborted) return
    }
    const selected = recSelectedJob.value
    if (selected && Object.hasOwn(selected, 'result')) {
      loadedResult.value = { id: selected.id, result: selected.result }
    }
    if (requestedId && !selected) selectedJobs.value[recommendationMode.value] = ''
    return recJobs.value.some(activeJob) ? 1000 : 5000
  },
  problem => { recPollError.value = problem.message },
)

async function submitRecommendation(mode, payload) {
  if (recSubmitting.value) return
  recSubmitting.value = true
  recActionError.value = ''
  try {
    const job = await post('/api/hero-core/recommend/start', payload)
    if (!recJobs.value.some(row => job.id === row.id)) {
      recJobs.value = [...recJobs.value, { ...job, hero_name: payload.hero_name, mode }]
    }
    selectedJobs.value[mode] = job.id
    recRevision.value++
  } catch (problem) {
    recActionError.value = problem.message
  } finally {
    recSubmitting.value = false
  }
}

async function runRec() {
  const hero = coreHeroes.value.find(row => row.hero_core_id === recHero.value)
  if (!hero || !recCore.value) return
  if (globalBonusesDirty.value && !(await saveGlobalBonuses(true))) return
  return submitRecommendation('single', {
    hero_core_id: recHero.value, hero_name: hero.hero_name, policy: recPolicy.value,
    target_def: Number(recDef.value), enemy_count: Number(recEnemies.value),
    top_k: Number(recTop.value), trials: Number(recTrials.value),
    candidate_per_slot: Number(recCandidates.value), control_immune: true, sets_only: setsOnly.value,
    ...(supportHero.value ? { support_recommendation_mode: supportMode.value } : {}),
  })
}
async function runTeam() {
  if (selectedRows.value.length < 2 || selectedRows.value.length > 10) return
  if (globalBonusesDirty.value && !(await saveGlobalBonuses(true))) return
  return submitRecommendation('team', {
    team: true, hero_core_ids: selectedRows.value.map(hero => hero.hero_core_id),
    hero_name: selectedRows.value.map(hero => hero.hero_name).join(' / '),
    team_mode: teamMode.value, sets_only: setsOnly.value, target_def: Number(teamTargetDef.value),
    enemy_count: Number(teamEnemies.value), trials: Number(teamTrials.value),
    candidate_per_slot: Number(teamCandidates.value), team_candidate_pool: Number(teamCandidatePool.value),
    ...(teamMode.value === 'priority' ? teamPriorityPayload() : {}),
    control_immune: true,
  })
}
function jobStatus(status) {
  const labels = {
    queued: ['排队中', 'Queued'], starting: ['准备中', 'Starting'], screening: ['筛选中', 'Screening'],
    refining: ['精算中', 'Refining'], completed: ['已完成', 'Completed'], failed: ['失败', 'Failed'],
    cancelled: ['已取消', 'Cancelled'],
  }
  return labels[status]?.[zh.value ? 0 : 1] || status
}
function jobProgress(job) {
  if (job.status === 'completed') return 100
  if (job.overall_total) return Math.min(100, Math.round((job.overall_completed || 0) / job.overall_total * 100))
  return 0
}
function openRecJob(job) {
  selectedBuild.value = null
  selectedJobs.value[jobMode(job)] = job.id
  recommendationMode.value = jobMode(job)
}
async function cancelRecJob(job) {
  if (cancellingJob.value) return
  cancellingJob.value = job.id
  recActionError.value = ''
  try {
    await post('/api/hero-core/recommend/cancel', { id: job.id })
  } catch (problem) {
    recActionError.value = problem.message
  } finally {
    cancellingJob.value = ''
    recRevision.value++
  }
}
const recResultCategory=computed(()=>String(recResult.value?.results?.[0]?.recommendation_profile?.category||'output').toLowerCase())
const recIsOutputResult=computed(()=>recResultCategory.value==='output')
function recScore(r){return recIsOutputResult.value?(r?.equivalent_60s?.mean??r?.role_score):(r?.role_score??r?.equivalent_60s?.mean)}
function recSecondaryMetric(r){const m=r?.role_metrics||{},c=recResultCategory.value;if(c==='tank')return m.defense_gain;if(c==='healing')return m.healing_effect;if(c==='support')return m.set_utility;return r?.actual_60s?.mean}
function recSecondaryLabel(){const c=recResultCategory.value;if(recIsOutputResult.value)return t('actual60');if(c==='tank')return zh.value?'防御增益':'DEF Gain';if(c==='healing')return zh.value?'治疗效果':'Healing';if(c==='support')return zh.value?'套装收益':'Set Utility';return zh.value?'角色指标':'Role Metric'}
function recSecondaryText(r){const value=recSecondaryMetric(r);if(recIsOutputResult.value)return n(value,0);return recResultCategory.value==='support'?n(value,3):pct(value)}
function recPanelStats(r){const p=r?.panel||{},m=r?.role_metrics||{},c=recResultCategory.value;if(recIsOutputResult.value){const a=[`ATK ${n(p.atk,0)}`,`${zh.value?'暴击':'CRIT'} ${pct(p.crit_rate)}`,`${zh.value?'暴伤':'CRIT DMG'} ${pct(p.crit_dmg)}`,`${zh.value?'攻速':'ATK SPD'} ${n(p.atk_speed,0)}`];if(p.attack_interval!=null)a.push(`${zh.value?'间隔':'Interval'} ${n(p.attack_interval,3)}s`);return a}if(c==='tank')return [`HP ${n(p.hp,0)}`,`DEF ${n(p.defense,0)}`,`${zh.value?'生命增益':'HP Gain'} ${pct(m.hp_gain)}`,`${zh.value?'防御增益':'DEF Gain'} ${pct(m.defense_gain)}`];if(c==='healing')return [`ATK ${n(p.atk,0)}`,`HP ${n(p.hp,0)}`,`${zh.value?'治疗':'Healing'} ${pct(m.healing_effect)}`,`${zh.value?'怒气':'Rage'} ${pct(m.rage_regen)}`];return [`ATK SPD ${n(p.atk_speed,0)}`,`${zh.value?'怒气':'Rage'} ${pct(p.rage_regen)}`,`HP ${n(p.hp,0)}`,`${zh.value?'套装收益':'Set Utility'} ${n(m.set_utility,3)}`]}
function recVal(r,k){return k==='ed60'?recScore(r):k==='actual'?recSecondaryMetric(r):k==='delta'?r.delta_vs_best:r[k]}
const recRows=computed(()=>{const rows=recResult.value?.results||[],s=recSort.value;return [...rows].sort((a,b)=>cmp(recVal(a,s.key),recVal(b,s.key))*(s.direction==='asc'?1:-1))})
const recBestBuild=computed(()=>{const rows=recResult.value?.results||[];return rows.find(row=>Number(row.rank)===1)||rows[0]||null})
const recBestEnhancements=computed(()=>Array.isArray(recBestBuild.value?.enhancement_recommendations)?recBestBuild.value.enhancement_recommendations:null)
function buildLabel(id){const x=equipment.value.find(e=>e.item_id===id);return x?`#${x._seq} · ${slotName(x)} · ${term(x.set_name)||x.set_id}`:`#${seqOf(id)}`}
function buildGear(id){return equipment.value.find(e=>e.item_id===id)||{item_id:id,stats:[]}}
function buildAscension(row,id){return(row?.upgrade_recommendations||row?.ascended_items||[]).find(x=>x.item_id===id)||null}
function buildProjection(row,id){return(row?.equipment_projection?.items||[]).find(x=>x.item_id===id)||null}
function buildFinalSet(row,id){return(row?.final_set_states||[]).find(x=>x.item_id===id)||null}
function projectedStatLabel(s){return s?statLabel({stat_type:s.stat_type,stat_value:s.projected_value}):'—'}
function projectedMainStat(row,id){return buildProjection(row,id)?.stats?.find(x=>Number(x.stat_index)===0||x.stat_source==='main')||null}
function projectedSubStats(row,id){const p=buildProjection(row,id);return(p?.stats||[]).filter(x=>Number(x.stat_index)!==0&&x.stat_source!=='main').sort((a,b)=>Number(a.stat_index)-Number(b.stat_index))}
function projectedLevel(row,id){return buildProjection(row,id)?.projected_level}
function buildFinalSetLabel(row,id){const final=buildFinalSet(row,id);return final?(term(final.set_name)||final.set_id):(term(buildGear(id).set_name)||buildGear(id).set_id||'—')}
function enhancementMetricName(metric){return metric==='equivalent_60s_damage'?'ED60':(zh.value?'角色评分':'Role Score')}
function enhancementItemLabel(item){const gear=buildGear(item.item_id);return [`#${gear._seq||seqOf(item.item_id)}`,pair(SLOT,item.slot,item.slot),term(item.set_name)||item.set_id].filter(Boolean).join(' · ')}
function enhancementGainText(item){const digits=item.metric==='equivalent_60s_damage'?0:3;return `+${n(item.estimated_gain,digits)} ${enhancementMetricName(item.metric)} · ${pct(item.estimated_gain_pct)}`}
function enhancementMethodLabel(build){const meta=build?.enhancement_recommendation_meta;if(!meta?.trials)return zh.value?'推荐即直接强化至满级':'Recommended upgrades go directly to cap';return zh.value?`推荐即拉满 · ${meta.trials} 次模拟`:`Enhance directly to cap · ${meta.trials} simulations`}
function openBuild(row){selectedBuild.value=row}

const device = ref({ connected: false, status: 'unknown', targets: [] })
const scan = ref({ status: 'idle', session_completed: 0, session_total: null })
const checking = ref(false), scanCommand = ref(''), scanPollError = ref('')
const startRow = ref(1), startColumn = ref(1), endRow = ref(null), endColumn = ref(null)
const scanActive = computed(() => ['starting', 'scanning', 'stopping'].includes(scan.value.status))
const scanComplete = computed(() => ['completed', 'stopped', 'failed'].includes(scan.value.status))
const scanRetrying = computed(() => scanActive.value && Number(scan.value.retry_count || 0) > 0)
const scanPercent = computed(() => scan.value.session_total ? Math.min(100, 100 * scan.value.session_completed / scan.value.session_total) : 0)
const scanHasWrites = state => Boolean(state.new_count || state.updated_count)
let refreshedScanId
function scanLabel(status) {
  const labels = {
    idle: ['尚未开始', 'Idle'], starting: ['准备启动', 'Starting'], scanning: ['识别中', 'Scanning'],
    stopping: ['正在停止', 'Stopping'], stopped: ['已停止', 'Stopped'], completed: ['识别完成', 'Completed'],
    failed: ['识别失败', 'Failed'],
  }
  return labels[status]?.[zh.value ? 0 : 1] || status
}
async function checkDevice() {
  if (checking.value) return
  checking.value = true
  try {
    const result = await api('/api/device/check')
    device.value = { ...result, status: 'connected', serial: result.targets?.includes(device.value.serial) ? device.value.serial : result.serial }
  } catch (problem) {
    device.value = { connected: false, status: 'failed', error: problem.message, targets: [] }
  } finally {
    checking.value = false
  }
}
watchStatus(
  [view, scanCommand],
  () => (view.value === 'scanner' || scanInventoryView()) && !scanCommand.value,
  async signal => {
    const state = await api('/api/scan/status?review=0', { signal })
    if (signal.aborted) return
    scanPollError.value = ''
    scan.value = state
    if (scanComplete.value && scanInventoryView() && state.id !== refreshedScanId && scanHasWrites(state)) {
      if (await loadEquipment({ includeCatalog: view.value === 'equipment' && !Object.keys(catalog.value).length, background: true })) refreshedScanId = state.id
    }
    return scanActive.value ? 1000 : undefined
  },
  problem => { scanPollError.value = problem.message },
)
async function startScan() {
  const [sr, sc, er, ec] = [startRow.value, startColumn.value, endRow.value, endColumn.value].map(Number)
  const valid = [sr, sc, er, ec].every(value => Number.isInteger(value) && value >= 1)
    && sc <= 8 && ec <= 8 && (er > sr || (er === sr && ec >= sc))
  if (!valid) {
    feedback(zh.value ? '请填写有效的起止行列，终止位置不能早于起始位置。' : 'Enter valid start and end positions. The end must not precede the start.')
    return
  }
  await sendScanCommand('start', { start_row: sr, start_column: sc, end_row: er, end_column: ec, serial: device.value.serial })
}
async function sendScanCommand(command, body) {
  if (scanCommand.value) return
  scanCommand.value = command
  feedback()
  try {
    scan.value = await post(`/api/scan/${command}`, command === 'stop' ? { id: scan.value.id } : body)
  } catch (problem) {
    feedback(problem)
  } finally {
    scanCommand.value = ''
  }
}
function sec(value) {
  if (value == null) return '—'
  return value < 60 ? `${value.toFixed(1)} s` : `${Math.floor(value / 60)}m ${Math.floor(value % 60)}s`
}

async function load(page = view.value) {
  resourceRequest++
  search.value = ''
  busy.value = false
  feedback()
  selectedBuild.value = null
  equipmentEditor.value.open = false
  resourceEditor.value.open = false
  if (page === 'dictionary') await loadDictionary()
  else if (page === 'equipment') await loadEquipment()
  else if (page === 'heroes') await loadHeroes()
  else if (page === 'recommendation') {
    const [heroDataReady] = await Promise.all([loadHeroes(), loadEquipment({ background: true }), loadGlobalBonuses()])
    if (view.value === page && heroDataReady) initializeRecommendation()
  } else if (page === 'scanner' && device.value.status === 'unknown') {
    checkDevice()
  }
}
watch(view, load)
onMounted(() => {
  window.addEventListener('hashchange', syncHash)
  loadTerms()
  load()
})
onUnmounted(() => window.removeEventListener('hashchange', syncHash))
</script>

<template>
<div class="eaia-shell">
<header class="app-header">
  <button class="app-brand" @click="go('heroes')">
    <span class="brand-mark" aria-hidden="true">E</span>
    <span><strong>EAIA</strong><small>{{ t('brand') }}</small></span>
  </button>
  <nav class="app-nav" :aria-label="zh ? '主导航' : 'Main navigation'">
    <a v-for="[mode, label] in NAV" :key="mode" :href="`#/${mode}`"
      :class="{ active: view === mode }" :aria-current="view === mode ? 'page' : undefined">{{ label }}</a>
  </nav>
  <div class="header-tools">
    <button class="language-button" @click="toggleLang">{{ zh ? 'EN' : '中文' }}</button>
  </div>
</header>
<main class="app-main">
<section class="page-heading">
  <h1>{{ t(view) }}</h1>
  <div v-if="view === 'heroes'" class="heading-actions">
    <input ref="fileInput" hidden type="file" accept="application/json,.json" @change="uploadHero">
    <button class="secondary-button" @click="downloadTemplate">{{ t('template') }}</button>
    <button class="primary-button" @click="fileInput?.click()">{{ t('upload') }}</button>
  </div>
  <div v-else-if="view === 'equipment'" class="heading-actions">
    <a class="secondary-button" href="#/scanner">{{ zh ? '从手机扫描' : 'Scan from Phone' }}</a>
    <button class="primary-button" :disabled="busy || !setOptions.length" @click="openEquipment('create')">{{ zh ? '手动录入' : 'Add Equipment' }}</button>
  </div>
</section>
<div v-if="message" class="notice success" role="status">{{ message }}</div>
<div v-if="error" class="notice error" role="alert">{{ error }}</div>

<section v-if="view==='dictionary'" class="page-grid data-grid"><aside class="side-panel"><div v-for="g in groups" :key="g.name" class="side-group"><h3>{{term(g.name)}}</h3><button v-for="x in g.items" :key="x.id" :class="{active:resourceId===x.id}" @click="loadResource(x.id)"><strong>{{term(x.title)}}</strong><small>{{x.description}}</small></button></div></aside><div class="content-panel"><div class="panel-heading"><div><h2>{{term(resourceMeta?.title)||'—'}}</h2><span>{{resourceMeta?.description}}</span></div><button class="primary-button" :disabled="busy || !resourceId" @click="openResource('create')">＋ {{t('add')}}</button></div><div class="table-toolbar"><label>⌕<input v-model="search" :aria-label="t('search')" :placeholder="t('search')"></label><span>{{resourceRows.length}}</span></div><div class="table-wrap"><div v-if="busy" class="empty-state" role="status">{{ zh ? '加载中…' : 'Loading…' }}</div><div v-else-if="!resourceRows.length" class="empty-state">{{ zh ? '没有匹配的数据。' : 'No matching records.' }}</div><table v-else><thead><tr><th v-for="f in fields" :key="f.name" @click="toggleSort(resourceSort,f.name)">{{term(f.label)}} <i>{{mark(resourceSort,f.name)}}</i></th><th>{{t('actions')}}</th></tr></thead><tbody><tr v-for="(r,i) in resourceRows" :key="i"><td v-for="f in fields" :key="f.name">{{cell(r[f.name],f)}}</td><td class="row-actions"><button @click="openResource('edit',r)">{{t('edit')}}</button><button class="danger" @click="delResource(r)">{{t('del')}}</button></td></tr></tbody></table></div></div></section>

<section v-else-if="view==='equipment'" class="content-panel full-panel">
  <div class="panel-heading">
    <div>
      <h2>{{ zh ? '装备列表' : 'Equipment List' }}</h2>
      <span>{{ equipmentRows.length }} / {{ equipment.length }}</span>
    </div>
    <div class="heading-actions">
      <button class="secondary-button danger-outline" :disabled="clearEquipmentBusy || resetAvailabilityBusy || availabilityPending.size || busy || !equipment.length" @click="clearAllEquipment">{{ clearEquipmentBusy ? '…' : (zh ? '清空装备' : 'Clear equipment') }}</button>
      <button class="secondary-button" :disabled="resetAvailabilityBusy || clearEquipmentBusy || availabilityPending.size || busy || !equipment.length" @click="resetAllEquipmentAvailability">{{ resetAvailabilityBusy ? '…' : (zh ? '重置全部配装状态' : 'Reset all build statuses') }}</button>
    </div>
  </div>
  <div class="table-toolbar">
    <label class="equipment-search-input">⌕<input v-model="search" :aria-label="t('search')" :placeholder="t('search')"></label>
    <label class="equipment-filter">
      <span>{{ t('slot') }}</span>
      <select v-model="equipmentSlotFilter">
        <option value="all">{{ zh ? '全部部位' : 'All slots' }}</option>
        <option v-for="x in slotOptions" :key="x.slot_id" :value="x.slot_id">{{ pair(SLOT,x.slot_id,x.slot_name) }}</option>
      </select>
    </label>
    <label class="equipment-filter">
      <span>{{ t('set') }}</span>
      <select v-model="equipmentSetFilter">
        <option value="all">{{ zh ? '全部套装' : 'All sets' }}</option>
        <option v-for="x in setOptions" :key="x.set_id" :value="x.set_id">{{ term(x.set_name) || x.set_id }}</option>
      </select>
    </label>
    <label class="equipment-filter">
      <span>{{ zh ? '特性' : 'Traits' }}</span>
      <select v-model="equipmentTraitFilter">
        <option v-for="x in equipmentTraitOptions" :key="x.value" :value="x.value">{{ x.label }}</option>
      </select>
    </label>
    <label class="equipment-filter">
      <span>{{ t('status') }}</span>
      <select v-model="equipmentStatusFilter">
        <option v-for="x in equipmentStatusOptions" :key="x.value" :value="x.value">{{ x.label }}</option>
      </select>
    </label>
  </div>
  <div v-if="busy" class="empty-state">{{ zh ? '正在加载装备数据…' : 'Loading equipment…' }}</div>
  <div v-else-if="!equipmentRows.length" class="empty-state">{{ equipment.length ? (zh ? '没有匹配的装备。' : 'No matching equipment.') : (zh ? '装备库为空。可扫描手机或手动录入。' : 'Inventory is empty. Scan your phone or add equipment manually.') }}</div>
  <div v-else class="table-wrap">
    <table class="equipment-table">
      <thead>
        <tr>
          <th @click="toggleSort(equipmentSort,'_seq')">{{ t('seq') }} <i>{{ mark(equipmentSort,'_seq') }}</i></th>
          <th @click="toggleSort(equipmentSort,'slot')">{{ t('slot') }} <i>{{ mark(equipmentSort,'slot') }}</i></th>
          <th @click="toggleSort(equipmentSort,'set')">{{ t('set') }} <i>{{ mark(equipmentSort,'set') }}</i></th>
          <th @click="toggleSort(equipmentSort,'quality')">{{ t('quality') }} <i>{{ mark(equipmentSort,'quality') }}</i></th>
          <th @click="toggleSort(equipmentSort,'trait')">{{ zh ? '特性' : 'Traits' }} <i>{{ mark(equipmentSort,'trait') }}</i></th>
          <th @click="toggleSort(equipmentSort,'enhancement_level')">{{ t('level') }} <i>{{ mark(equipmentSort,'enhancement_level') }}</i></th>
          <th @click="toggleSort(equipmentSort,'main')">{{ t('main') }} <i>{{ mark(equipmentSort,'main') }}</i></th>
          <th @click="toggleSort(equipmentSort,'sub')">{{ t('sub') }} <i>{{ mark(equipmentSort,'sub') }}</i></th>
          <th>{{ t('status') }}</th>
          <th>{{ t('actions') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in equipmentPageRows" :key="r.item_id">
          <td><strong>{{ r._seq }}</strong></td>
          <td>{{ slotName(r) }}</td>
          <td>{{ term(r.set_name) || r.set_id }}</td>
          <td>{{ qualityName(r) }}</td>
          <td class="trait-cell">
            <div v-if="hasEquipmentTraits(r)" class="equipment-traits">
              <span v-if="hasExclusiveTrait(r)" class="trait-chip exclusive" :title="exclusiveLabel(r)">
                <small>{{ exclusiveKindLabel(r) }}</small>
                <strong>{{ term(r.team_exclusive_name || r.exclusive_target) || '—' }}</strong>
              </span>
              <span v-if="hasMutationTrait(r)" class="trait-chip mutation" :title="variantLabel(r)">
                <small>{{ zh ? '异化词条' : 'Mutation' }}</small>
                <strong>{{ term(r.mutation_effect_name) || (zh ? '待补录' : 'Pending') }}</strong>
              </span>
            </div>
            <span v-else class="trait-empty">—</span>
          </td>
          <td>+{{ r.enhancement_level ?? 0 }}</td>
          <td class="main-stat">{{ statLabel(mainStat(r)) }}</td>
          <td>
            <div class="stacked-stats">
              <span v-for="s in subStats(r)" :key="s.stat_index">{{ statLabel(s) }}</span>
            </div>
          </td>
          <td>
            <button type="button" class="availability-button" :class="r.available ? 'on' : 'off'" :disabled="availabilityPending.has(r.item_id) || resetAvailabilityBusy || clearEquipmentBusy" @click="toggleEquipmentAvailability(r)">{{ r.available ? (zh ? '可参与配装' : 'Available for builds') : (zh ? '不参与配装' : 'Excluded from builds') }}</button>
            <span v-if="r.locked" class="status-chip lock">{{ zh ? '已锁定' : 'Locked' }}</span>
          </td>
          <td class="row-actions">
            <button @click="openEquipment('edit',r)">{{ t('edit') }}</button>
            <button class="danger" @click="delEquipment(r)">{{ t('del') }}</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <div v-if="!busy && equipmentPageCount > 1" class="pagination">
    <button class="secondary-button" :disabled="equipmentPage===1" @click="equipmentPage--">{{ zh ? '上一页' : 'Previous' }}</button>
    <span>{{ equipmentPage }} / {{ equipmentPageCount }}</span>
    <button class="secondary-button" :disabled="equipmentPage===equipmentPageCount" @click="equipmentPage++">{{ zh ? '下一页' : 'Next' }}</button>
  </div>
</section>

<section v-else-if="view==='heroes'" class="hero-workspace">
  <div class="table-toolbar hero-toolbar hero-toolbar-rich">
    <label class="hero-search">⌕<input v-model="heroSearch" :aria-label="t('search')" :placeholder="zh ? '搜索英雄、称号、阵营、技能…' : 'Search heroes, titles, factions, skills…'"></label>
    <select v-model="role" :aria-label="zh ? '职业' : 'Role'"><option value="all">{{zh?'全部职业':'All Roles'}}</option><option v-for="x in roles" :key="x" :value="x">{{term(x)}}</option></select>
    <select v-model="faction" :aria-label="zh ? '阵营' : 'Faction'"><option value="all">{{zh?'全部阵营':'All Factions'}}</option><option v-for="x in factionOptions" :key="x" :value="x">{{term(x)}}</option></select>
    <select v-model="heroProfileFilter" :aria-label="zh ? '推荐定位' : 'Build profile'"><option value="all">{{zh?'全部定位':'All Profiles'}}</option><option v-for="x in HERO_CATEGORY_OPTIONS" :key="x" :value="x">{{heroCategoryLabel(x)}}</option></select>
    <span class="hero-toolbar-count">{{ zh ? `显示 ${filteredHeroes.length} / ${heroes.length}` : `${filteredHeroes.length} / ${heroes.length}` }}</span>
  </div>
  <div class="hero-layout">
    <aside class="hero-list panel-card" :aria-label="zh ? '英雄列表' : 'Hero list'">
      <div v-if="!filteredHeroes.length" class="empty-state">{{ busy ? (zh ? '加载中…' : 'Loading…') : (zh ? '没有匹配的英雄。' : 'No matching heroes.') }}</div>
      <button v-for="h in visibleHeroes" :key="h.hero_key" :class="{active:selectedHero?.hero_key===h.hero_key}" @click="heroKey=h.hero_key">
        <span class="hero-avatar">{{h.hero_name?.slice(0,1)}}</span>
        <span class="hero-list-text"><strong>{{term(h.hero_name)}}</strong><small>{{term(h.role)||'—'}} · {{term(h.faction)||'—'}}</small></span>
        <i :class="h.hero_core_available ? heroCategory(h) : 'plain'">{{h.hero_core_available ? heroCategoryLabel(heroCategory(h)) : t('nocore')}}</i>
      </button>
      <div v-if="visibleHeroes.length < filteredHeroes.length" class="hero-list-more">
        <button class="secondary-button" @click="heroVisibleLimit += 120">{{ zh ? `再显示 120 名（剩余 ${filteredHeroes.length - visibleHeroes.length}）` : `Show 120 more (${filteredHeroes.length - visibleHeroes.length} left)` }}</button>
      </div>
    </aside>
    <article v-if="selectedHero" class="hero-detail panel-card">
      <header class="hero-detail-head">
        <div class="hero-avatar large">{{ selectedHero.hero_name?.slice(0,1) }}</div>
        <div class="hero-head-main">
          <div class="hero-kicker">
            <span>{{ heroModelLabel }}</span>
            <span class="hero-category-pill" :class="heroCategory(selectedHero)">{{ heroCategoryLabel(heroCategory(selectedHero)) }}</span>
            <span v-if="heroValidationCount" class="hero-audit-pill warn">{{ zh ? `待复核 ${heroValidationCount}` : `${heroValidationCount} checks` }}</span>
            <span v-else class="hero-audit-pill ok">{{ zh ? '已校验' : 'Checked' }}</span>
          </div>
          <h2>{{ term(selectedHero.hero_name) }}<small v-if="selectedHero.title">「{{ term(selectedHero.title) }}」</small></h2>
          <div class="hero-head-meta">
            <span>{{ term(selectedHero.role)||'—' }}</span>
            <span>{{ damageTypeLabel(selectedHero.damage_type) }}</span>
            <span v-if="selectedHero.faction">{{ term(selectedHero.faction) }}</span>
            <span v-if="heroQualityText">{{ heroQualityText }}</span>
            <b v-if="selectedHero.hero_core_available">{{ t('core') }}</b>
          </div>
        </div>
      </header>
      <p class="hero-summary">{{ selectedHero.mechanic_summary||'—' }}</p>
      <div v-if="heroMeta?.tags?.length" class="hero-tag-row"><span v-for="tag in heroMeta.tags" :key="tag">{{ term(tag) }}</span></div>
      <div class="hero-meta-bar">
        <div><small>{{ zh ? '推荐定位' : 'Profile' }}</small><strong>{{ heroCategoryLabel(heroCategory(selectedHero)) }}</strong></div>
        <div><small>{{ zh ? '主缩放属性' : 'Primary stat' }}</small><strong>{{ profileStatLabel(selectedHero.recommendation_profile?.primary_scaling_stat) }}</strong></div>
        <div><small>{{ zh ? '费用 / 阻挡' : 'Cost / Block' }}</small><strong>{{ heroMeta?.cost!=null || heroMeta?.block!=null ? `${n(heroMeta.cost,0)} / ${n(heroMeta.block,0)}` : '—' }}</strong></div>
        <div><small>{{ zh ? '再部署' : 'Redeploy' }}</small><strong>{{ heroMeta?.redeploy!=null ? `${n(heroMeta.redeploy,0)} s` : '—' }}</strong></div>
        <div><small>{{ zh ? '核心版本' : 'Core version' }}</small><strong>{{ heroCoreVersion || '—' }}</strong></div>
        <div><small>{{ zh ? '数据版本' : 'Data version' }}</small><strong>{{ heroGameVersion || '—' }}</strong></div>
      </div>
      <div v-if="heroCoreDetailLoading" class="hero-detail-loading">{{ zh ? '正在加载 HeroCore 详情…' : 'Loading HeroCore details…' }}</div>
      <div v-if="heroCoreDetailError" class="hero-detail-error"><span>{{ heroCoreDetailError }}</span><button class="secondary-button" @click="loadHeroCoreDetail(selectedHero.hero_core_id||selectedHero.hero_key)">{{ zh ? '重试' : 'Retry' }}</button></div>
      <section>
        <div class="section-title"><h3>{{ t('attr') }}</h3><small>{{ zh ? '满级 · 满进阶 · 觉醒不计' : 'Max level · Max advancement · A0' }}</small></div>
        <div class="attribute-grid"><div v-for="a in selectedHeroAttributes" :key="a.name"><small>{{ term(a.name) }}</small><strong>{{ attributeDisplay(a) }}</strong></div></div>
      </section>
      <section>
        <div class="section-title"><h3>{{ t('skills') }}</h3><small>{{ selectedHero.skills?.length || 0 }} {{ zh ? '项' : 'entries' }}</small></div>
        <div v-if="!selectedHero.skills?.length" class="empty-state">{{ zh ? '暂无技能数据。' : 'No skill data.' }}</div>
        <div v-else class="skill-grid">
          <article v-for="s in selectedHero.skills" :key="s.skill_key" class="skill-card">
            <header><span class="skill-type" :class="s.skill_type">{{ skillTypeLabel(s.skill_type) }}</span><strong>{{ term(s.skill_name) }}</strong></header>
            <p class="skill-description">{{ s.description||'—' }}</p>
            <div v-if="skillMetaItems(s).length" class="skill-meta"><span v-for="m in skillMetaItems(s)" :key="m">{{ m }}</span></div>
            <div v-if="skillRelated(s).length" class="skill-related"><span>{{ zh ? '关联效果' : 'Related effects' }}</span><ul><li v-for="r in skillRelated(s)" :key="r.id||r.name"><b>{{ term(r.name) }}</b><em v-if="r.description">{{ r.description }}</em></li></ul></div>
          </article>
        </div>
      </section>
      <section v-if="selectedHero.talents?.length">
        <div class="section-title"><h3>{{ t('talents') }}</h3><small>{{ selectedHero.talents.length }} {{ zh ? '项' : 'entries' }}</small></div>
        <div class="skill-grid">
          <article v-for="(x,index) in selectedHero.talents" :key="x.id||index" class="skill-card talent-card">
            <header><span class="skill-type" :class="x.type">{{ skillTypeLabel(x.type) }}</span><strong>{{ term(x.name) }}</strong></header>
            <p class="skill-description">{{ x.description||'—' }}</p>
            <div v-if="skillMetaItems(x).length" class="skill-meta"><span v-for="m in skillMetaItems(x)" :key="m">{{ m }}</span></div>
            <div v-if="skillRelated(x).length" class="skill-related"><span>{{ zh ? '关联效果' : 'Related effects' }}</span><ul><li v-for="r in skillRelated(x)" :key="r.id||r.name"><b>{{ term(r.name) }}</b><em v-if="r.description">{{ r.description }}</em></li></ul></div>
          </article>
        </div>
      </section>
      <section v-if="heroAwakenings.length || heroCoreDetailLoading">
        <div class="section-title"><h3>{{ zh ? '觉醒' : 'Awakenings' }}</h3><small>{{ heroAwakenings.length || '…' }} {{ zh ? '阶' : 'tiers' }}</small></div>
        <div v-if="heroAwakenings.length" class="awakening-grid">
          <article v-for="(a,index) in heroAwakenings" :key="a.level||index"><b>A{{ a.level||index+1 }}</b><p>{{ a.description||'—' }}</p></article>
        </div>
        <div v-else class="hero-detail-loading">{{ zh ? '正在读取觉醒说明…' : 'Loading awakening details…' }}</div>
      </section>
      <section class="audit-section">
        <div class="section-title"><h3>{{ zh ? '数据校验与来源' : 'Validation & sources' }}</h3><small>{{ zh ? '用于校对和查漏补缺' : 'For audit and follow-up' }}</small></div>
        <div class="audit-box" :class="{warn:heroValidationCount}">
          <header><strong>{{ heroValidationCount ? (zh ? `待复核 ${heroValidationCount} 项` : `${heroValidationCount} checks`) : (zh ? '当前无额外校验项' : 'No extra checks') }}</strong></header>
          <ul v-if="heroValidationCount" class="audit-list"><li v-for="(item,index) in heroValidation" :key="index">{{ item }}</li></ul>
        </div>
        <details v-if="heroAssumptions.length" class="audit-details"><summary>{{ zh ? `计算假设（${heroAssumptions.length}）` : `Assumptions (${heroAssumptions.length})` }}</summary><ul><li v-for="(item,index) in heroAssumptions" :key="index">{{ item }}</li></ul></details>
        <div v-if="heroSources.length" class="source-list"><span v-for="(src,index) in heroSources" :key="index" class="source-item"><a :href="src.url" target="_blank" rel="noreferrer">{{ sourceLabel(src.kind) }}</a><small v-if="src.updated_at">{{ formatSourceDate(src.updated_at) }}</small></span></div>
        <details class="audit-details"><summary>{{ zh ? '原始技术字段' : 'Technical fields' }}</summary><dl class="tech-grid"><div><dt>Hero ID</dt><dd>{{ selectedHero.hero_key }}</dd></div><div><dt>{{ zh ? '核心版本' : 'Core version' }}</dt><dd>{{ heroCoreVersion||'—' }}</dd></div><div><dt>{{ zh ? '数据版本' : 'Data version' }}</dt><dd>{{ heroGameVersion||'—' }}</dd></div><div><dt>{{ zh ? '来源英雄 ID' : 'Source hero ID' }}</dt><dd>{{ heroMeta?.source_hero_id||'—' }}</dd></div></dl></details>
      </section>
    </article>
    <div v-else class="hero-detail panel-card hero-detail-empty">{{ busy ? (zh ? '正在加载英雄数据…' : 'Loading hero data…') : (zh ? '请选择左侧英雄查看详情。' : 'Select a hero to inspect details.') }}</div>
  </div>
</section>

<section v-else-if="view === 'recommendation'" class="recommendation-workspace">
  <div class="mode-switch" role="group" :aria-label="zh ? '配装模式' : 'Build mode'">
    <button :aria-pressed="recommendationMode === 'single'" @click="recommendationMode = 'single'">{{ zh ? '单英雄' : 'Single Hero' }}</button>
    <button :aria-pressed="recommendationMode === 'team'" @click="recommendationMode = 'team'">{{ zh ? '团队' : 'Team' }}</button>
  </div>
  <p v-if="recActionError || recPollError" class="notice error" role="alert">{{ recActionError || recPollError }}</p>
  <div class="recommend-layout">
    <form class="config-card panel-card" @submit.prevent="recommendationMode === 'single' ? runRec() : runTeam()">
      <div class="panel-heading compact"><h2>{{ zh ? '配装条件' : 'Build Settings' }}</h2></div>
      <div class="global-bonus-block">
        <div class="global-bonus-heading">
          <strong>{{ zh ? '万神殿全局加成' : 'Global Pantheon Bonuses' }}</strong>
          <small>{{ zh ? '对所有英雄的基础属性生效；修改后可保存，开始计算时也会自动保存。' : 'Applies to every hero base attribute; save explicitly or automatically when a build starts.' }}</small>
        </div>
        <div class="two-cols">
          <label><span>{{ zh ? '攻击加成 (%)' : 'Attack Bonus (%)' }}</span><input v-model.number="globalBonuses.attack_pct" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
          <label><span>{{ zh ? '生命加成 (%)' : 'HP Bonus (%)' }}</span><input v-model.number="globalBonuses.hp_pct" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
          <label><span>{{ zh ? '怒气恢复效率 (%)' : 'Rage Recovery (%)' }}</span><input v-model.number="globalBonuses.rage_recovery_efficiency" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
          <label><span>{{ zh ? '暴击伤害 (%)' : 'Crit Damage (%)' }}</span><input v-model.number="globalBonuses.crit_dmg" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
          <label><span>{{ zh ? '攻击速度' : 'Attack Speed' }}</span><input v-model.number="globalBonuses.atk_speed" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
          <label><span>{{ zh ? '治疗效果 (%)' : 'Healing Effect (%)' }}</span><input v-model.number="globalBonuses.healing_effect" type="number" step="0.1" @input="globalBonusesDirty = true"></label>
        </div>
        <div class="global-bonus-actions">
          <button type="button" class="secondary-button" :disabled="globalBonusesLoading || globalBonusesSaving" @click="saveGlobalBonuses(false)">
            {{ globalBonusesSaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存全局加成' : 'Save Bonuses') }}
          </button>
          <small class="helper">{{ zh ? '攻速按“基础100 + 此处加成 + 装备”计算，并按英雄基础攻击间隔套用阈值档位。' : 'Attack speed uses base 100 + these bonuses + gear, then applies breakpoints for the hero base interval.' }}</small>
        </div>
      </div>
      <template v-if="recommendationMode === 'single'">
        <label><span>{{ zh ? '英雄' : 'Hero' }}</span>
          <select v-model="recHero" required>
            <option v-for="hero in coreHeroes" :key="hero.hero_core_id" :value="hero.hero_core_id">{{ term(hero.hero_name) }}</option>
          </select>
        </label>
        <label v-if="policies.length"><span>{{ t('policy') }}</span>
          <select v-model="recPolicy"><option v-for="policy in policies" :key="policy.value" :value="policy.value">{{ term(policy.label) }}</option></select>
        </label>
        <label v-if="supportHero"><span>{{ zh ? '辅助推荐算法' : 'Support Recommendation' }}</span>
          <select v-model="supportMode">
            <option :value="supportModes.manual">{{ zh ? '手动爆发 / 词条优先级' : 'Manual burst / stat priority' }}</option>
            <option :value="supportModes.auto">{{ zh ? '自动战斗 / 综合收益' : 'Auto battle / utility' }}</option>
          </select>
          <small class="helper">{{ supportMode === supportModes.auto
            ? (zh ? '按 HeroCore 自动战斗时间轴计算增益，缺少收益模型时按面板评分。' : 'Scores buff uptime on the HeroCore timeline, with a panel-based fallback.')
            : (zh ? '按 HeroCore 定义的词条优先级推荐，适用于手动对齐主输出爆发。' : 'Ranks stats by HeroCore priority for manual burst alignment.') }}</small>
        </label>
        <div class="two-cols">
          <label><span>{{ t('targetDef') }}</span><input v-model.number="recDef" type="number" min="0" step="any" required></label>
          <label><span>{{ t('enemies') }}</span><input v-model.number="recEnemies" type="number" min="1" required></label>
          <label><span>{{ t('topK') }}</span><input v-model.number="recTop" type="number" min="1" max="20" required></label>
          <label><span>{{ t('trials') }}</span><input v-model.number="recTrials" type="number" min="1" max="256" required></label>
        </div>
        <label><span>{{ t('candidate') }}</span><input v-model.number="recCandidates" type="number" min="1" max="8" required></label>
      </template>
      <template v-else>
        <label><span>{{ zh ? '分配策略' : 'Allocation Strategy' }}</span>
          <select v-model="teamMode">
            <option value="priority">{{ zh ? '关键英雄优先（推荐）' : 'Protect key heroes' }}</option>
            <option value="total">{{ zh ? '最大化团队总输出' : 'Maximize team output' }}</option>
            <option value="ordered">{{ zh ? '严格按全局顺序分配' : 'Strict allocation order' }}</option>
          </select>
        </label>
        <label v-if="teamMode === 'priority'"><span>{{ zh ? '关键英雄保护强度' : 'Key Hero Protection' }}</span>
          <select v-model="priorityProtection">
            <option value="relaxed">{{ zh ? '宽松 · 更偏整体收益' : 'Relaxed · maximize total gain' }}</option>
            <option value="standard">{{ zh ? '标准 · 适度保护' : 'Standard · balanced' }}</option>
            <option value="strict">{{ zh ? '严格 · 优先保关键英雄' : 'Strict · protect key heroes' }}</option>
          </select>
          <small class="helper">{{ zh ? '高优先英雄只损失少量时仍可让出装备；损失超过保护阈值后惩罚会快速增加。' : 'High-priority heroes may concede small losses; penalties rise quickly beyond their protection threshold.' }}</small>
        </label>
        <div class="hero-pick">
          <strong>{{ zh ? '团队英雄' : 'Team Heroes' }}</strong>
          <p class="helper">{{ teamMode === 'priority'
            ? (zh ? '按类型分别排序；先选英雄，再用上下箭头调整同类型内优先级。' : 'Heroes are ranked independently inside each type using the arrow controls.')
            : (zh ? '选择 2 至 10 名输出英雄。' : 'Choose 2 to 10 damage dealers.') }}</p>
          <template v-if="teamMode === 'priority'">
            <div v-for="group in selectedTeamGroups" :key="group.value" class="team-priority-group">
              <strong>{{ teamHeroTypeLabel(group.value) }}</strong>
              <div v-for="(hero, index) in group.heroes" :key="hero.hero_core_id" class="selected-hero">
                <span>{{ index + 1 }}. {{ term(hero.hero_name) }}</span>
                <div>
                  <button type="button" :disabled="index === 0" :aria-label="zh ? '提高类型内优先级' : 'Increase type priority'" @click="moveHero(hero.hero_core_id, -1)">↑</button>
                  <button type="button" :disabled="index === group.heroes.length - 1" :aria-label="zh ? '降低类型内优先级' : 'Decrease type priority'" @click="moveHero(hero.hero_core_id, 1)">↓</button>
                  <button type="button" :aria-label="zh ? '移除英雄' : 'Remove hero'" @click="removeHero(hero.hero_core_id)">×</button>
                </div>
              </div>
            </div>
          </template>
          <template v-else>
            <div v-for="(hero, index) in selectedRows" :key="hero.hero_core_id" class="selected-hero">
              <span>{{ index + 1 }}. {{ term(hero.hero_name) }}</span>
              <div>
                <button type="button" :disabled="index === 0" :aria-label="zh ? '上移英雄' : 'Move hero up'" @click="moveHero(hero.hero_core_id, -1)">↑</button>
                <button type="button" :disabled="index === selectedRows.length - 1" :aria-label="zh ? '下移英雄' : 'Move hero down'" @click="moveHero(hero.hero_core_id, 1)">↓</button>
                <button type="button" :aria-label="zh ? '移除英雄' : 'Remove hero'" @click="removeHero(hero.hero_core_id)">×</button>
              </div>
            </div>
          </template>
          <div class="hero-add">
            <select v-model="addHero" :aria-label="zh ? '添加团队英雄' : 'Add team hero'">
              <option value="">{{ teamMode === 'priority' ? (zh ? '选择英雄' : 'Select a hero') : (zh ? '选择输出英雄' : 'Select a damage dealer') }}</option>
              <option v-for="hero in availableHeroes" :key="hero.hero_core_id" :value="hero.hero_core_id">{{ term(hero.hero_name) }}<template v-if="teamMode === 'priority'"> · {{ teamHeroTypeLabel(teamHeroType(hero)) }}</template></option>
            </select>
            <button type="button" class="secondary-button" :disabled="!addHero || selectedRows.length >= 10" @click="addSelectedHero">{{ t('add') }}</button>
          </div>
        </div>
        <div class="two-cols">
          <label><span>{{ t('targetDef') }}</span><input v-model.number="teamTargetDef" type="number" min="0" step="any" required></label>
          <label><span>{{ t('enemies') }}</span><input v-model.number="teamEnemies" type="number" min="1" required></label>
          <label><span>{{ t('trials') }}</span><input v-model.number="teamTrials" type="number" min="1" max="256" required></label>
          <label><span>{{ t('candidate') }}</span><input v-model.number="teamCandidates" type="number" min="1" max="8" required></label>
        </div>
        <label v-if="teamMode !== 'ordered'"><span>{{ zh ? '每英雄团队候选池' : 'Team Candidates / Hero' }}</span>
          <input v-model.number="teamCandidatePool" type="number" min="4" max="64" required>
        </label>
      </template>
      <label class="check-field">
        <input v-model="setsOnly" type="checkbox">
        <span>{{ zh ? '仅完整套装（左侧 2 件，右侧 3 件）' : 'Complete sets only (2 left, 3 right)' }}</span>
      </label>
      <button type="submit" class="primary-button wide"
        :disabled="recSubmitting || (recommendationMode === 'single' ? !recCore || recCoreLoading : selectedRows.length < 2 || recPanelBusy)">
        {{ recSubmitting ? (zh ? '正在提交…' : 'Submitting…') : t('run') }}
      </button>
    </form>

    <div class="content-panel recommendation-results">
      <div class="panel-heading">
        <div>
          <h2>{{ zh ? '配装结果' : 'Build Results' }}</h2>
          <span v-if="recSelectedJob">{{ term(recSelectedJob.hero_name) }}</span>
        </div>
        <span v-if="recSelectedJob" role="status" class="state-tag" :data-status="recSelectedJob.status">{{ jobStatus(recSelectedJob.status) }}</span>
      </div>
      <div v-if="recSelectedJob?.status === 'failed'" class="notice error" role="alert">{{ recSelectedJob.error || jobStatus('failed') }}</div>
      <div v-else-if="recPanelBusy || recResultLoading" class="empty-state" role="status">
        {{ recResultLoading ? (zh ? '正在加载结果…' : 'Loading results…') : jobStatus(recSelectedJob.status) }}
        <template v-if="recPanelBusy && recSelectedJob.overall_total"> · {{ jobProgress(recSelectedJob) }}%</template>
      </div>
      <div v-else-if="recSelectedJob?.status === 'cancelled'" class="empty-state">{{ zh ? '此任务已取消。' : 'This job was cancelled.' }}</div>
      <div v-else-if="recResult?.team" class="team-result">
        <div class="team-summary">
          <template v-if="recResult.team_mode === 'priority'">
            <strong>{{ zh ? '团队目标分' : 'Team Objective' }} {{ n(recResult.team_objective_score, 3) }}</strong>
            <span>{{ zh ? '关键英雄优先' : 'Key-hero priority' }} · {{ zh ? '保护惩罚' : 'Penalty' }} {{ n(recResult.team_priority_penalty, 3) }} · {{ recResult.team_search_complete ? (zh ? '全局搜索完成' : 'Global search complete') : (zh ? '已按节点上限截断' : 'Node limit reached') }}</span>
          </template>
          <template v-else>
            <strong>{{ zh ? '团队 ED60' : 'Team ED60' }} {{ n(recResult.team_total_equivalent_60s, 0) }}</strong>
            <span>{{ recResult.team_mode === 'ordered' ? (zh ? '按序推荐' : 'Hero priority') : (zh ? '团队总输出最高' : 'Maximum team output') }}</span>
          </template>
        </div>
        <article v-for="hero in recResult.heroes" :key="hero.hero_core_id">
          <header>
            <strong><template v-if="recResult.team_mode === 'priority'">{{ teamHeroTypeLabel(hero.hero_type) }} #{{ hero.type_priority }} · </template><template v-else>{{ hero.priority }}. </template>{{ term(hero.hero_name) }}</strong>
            <span v-if="recResult.team_mode === 'priority' && hero.priority_metrics">
              {{ hero.hero_type === 'output' ? ('ED60 ' + n(hero.equivalent_60s, 0)) : ((zh ? '角色评分' : 'Role score') + ' ' + n(hero.equivalent_60s, 3)) }} · {{ zh ? '相对个人最佳' : 'vs best' }} -{{ pct(hero.priority_metrics.relative_loss) }} · {{ zh ? '保护惩罚' : 'Penalty' }} {{ n(hero.priority_metrics.priority_penalty, 3) }}
            </span>
            <span v-else>ED60 {{ n(hero.equivalent_60s, 0) }}</span>
          </header>
          <p class="helper">{{ zh ? '左侧' : 'Left' }} {{ teamSetLabel(hero.build, ['weapon', 'armor']) }} · {{ zh ? '右侧' : 'Right' }} {{ teamSetLabel(hero.build, ['bracelet', 'necklace', 'ring']) }}</p>
          <ul><li v-for="id in hero.build.item_ids" :key="id">{{ teamGearLabel(id, hero.build) }}</li></ul>
          <div v-if="Array.isArray(hero.build.enhancement_recommendations)" class="team-enhancement-plan">
            <div class="team-enhancement-head">
              <strong>{{ zh ? '强化推荐' : 'Upgrade Recommendation' }}</strong>
              <small>{{ hero.build.enhancement_recommendations.length ? (zh ? '推荐即直接拉满 · 按预计提升排序' : 'Enhance directly to cap · ranked by estimated gain') : (hero.build.enhancement_recommendation_meta?.all_at_cap ? (zh ? '已达强化上限' : 'All at cap') : (zh ? '等级信息不足' : 'Level data incomplete')) }}</small>
            </div>
            <ol v-if="hero.build.enhancement_recommendations.length">
              <li v-for="item in hero.build.enhancement_recommendations" :key="item.item_id">
                <span>{{ enhancementItemLabel(item) }}</span>
                <b>当前 +{{ item.current_level }} · 推荐拉满 +{{ item.target_level }}</b>
                <small>{{ enhancementGainText(item) }}</small>
              </li>
            </ol>
          </div>
        </article>
      </div>
      <div v-else-if="!recRows.length" class="empty-state">{{ recResult ? (zh ? '没有符合条件的配装。' : 'No matching builds.') : (zh ? '设置条件后开始计算，或从队列查看已有结果。' : 'Run a build search or select a previous job from the queue.') }}</div>
      <div v-else class="table-wrap">
        <table>
          <thead>
            <tr>
              <th @click="toggleSort(recSort, 'rank')"># <i>{{ mark(recSort, 'rank') }}</i></th>
              <th @click="toggleSort(recSort, 'ed60')">{{ recIsOutputResult ? t('ed60') : (zh ? '角色评分' : 'Role Score') }} <i>{{ mark(recSort, 'ed60') }}</i></th>
              <th @click="toggleSort(recSort, 'actual')">{{ recSecondaryLabel() }} <i>{{ mark(recSort, 'actual') }}</i></th>
              <th>{{ t('panel') }}</th>
              <th>{{ t('build') }}</th>
              <th @click="toggleSort(recSort, 'delta')">{{ t('delta') }} <i>{{ mark(recSort, 'delta') }}</i></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="build in recRows" :key="build.item_ids.join('|')">
              <td>
                <button class="text-button" @click="openBuild(build)"
                  :aria-label="zh ? `查看第 ${build.rank} 名配装` : `View build ranked ${build.rank}`">#{{ build.rank }}</button>
              </td>
              <td class="score-cell">
                <strong>{{ n(recScore(build), recIsOutputResult ? 0 : 3) }}</strong>
                <small v-if="recIsOutputResult">± {{ n(build.equivalent_60s?.stddev ?? build.equivalent_60s?.std, 0) }}</small>
              </td>
              <td>{{ recSecondaryText(build) }}</td>
              <td>
                <div class="mini-panel">
                  <span v-for="stat in recPanelStats(build)" :key="stat">{{ stat }}</span>
                </div>
              </td>
              <td>
                <div class="build-list">
                  <span v-for="id in build.item_ids" :key="id">{{ buildLabel(id) }}</span>
                </div>
              </td>
              <td>{{ pct(build.delta_vs_best) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <section v-if="recResult && !recResult.team && recBestBuild && recBestEnhancements" class="enhancement-plan">
        <div class="enhancement-plan-head">
          <div>
            <h3>{{ zh ? '强化推荐（推荐即拉满）' : 'Upgrade Recommendation (Direct to Cap)' }}</h3>
            <p>{{ zh ? '不推荐中间强化等级；只要装备进入推荐列表，就直接强化至满级上限。列表按从当前等级直接拉满后的预计提升排序，未解锁副词条采用模型估算。' : 'No intermediate enhancement levels are recommended: every listed item should be enhanced directly to its cap. Items are ranked by estimated gain from current level to cap; locked sub-stats use model estimates.' }}</p>
          </div>
          <span>{{ enhancementMethodLabel(recBestBuild) }}</span>
        </div>
        <p v-if="!recBestEnhancements.length" class="enhancement-all-cap">{{ recBestBuild.enhancement_recommendation_meta?.all_at_cap ? (zh ? '第 1 名配装的全部装备都已达到强化上限。' : 'Every item in the top build is already at its enhancement cap.') : (zh ? '暂无可评估的强化建议（部分等级信息缺失）。' : 'No upgrade estimate is available because some level data is missing.') }}</p>
        <div v-else class="enhancement-priority-list">
          <article v-for="item in recBestEnhancements" :key="item.item_id">
            <span class="enhancement-rank">{{ item.rank }}</span>
            <div class="enhancement-copy">
              <strong>{{ enhancementItemLabel(item) }}</strong>
              <small>{{ zh ? '预计提升' : 'Estimated gain' }} {{ enhancementGainText(item) }}</small>
            </div>
            <span class="enhancement-jump"><small>当前 +{{ item.current_level }}</small><b>推荐拉满 +{{ item.target_level }}</b></span>
          </article>
        </div>
      </section>
    </div>

    <aside class="recommend-queue panel-card">
      <div class="panel-heading compact"><h2>{{ zh ? '计算队列' : 'Calculation Queue' }}</h2></div>
      <div v-if="!recJobs.length" class="empty-state">{{ zh ? '暂无计算任务' : 'No jobs yet' }}</div>
      <ul v-else class="queue-list">
        <li v-for="job in [...recJobs].reverse()" :key="job.id" :class="{ selected: selectedJobId === job.id }">
          <button class="queue-job" type="button" :aria-pressed="selectedJobId === job.id" @click="openRecJob(job)">
            <strong>{{ term(job.hero_name) }}</strong>
            <small>{{ jobMode(job) === 'team' ? (zh ? '团队' : 'Team') : (zh ? '单英雄' : 'Single Hero') }} · {{ jobStatus(job.status) }}</small>
            <progress v-if="activeJob(job) && job.overall_total" :value="jobProgress(job)" max="100" :aria-label="jobStatus(job.status)"></progress>
          </button>
          <button v-if="job.status === 'queued'" class="queue-cancel text-button" type="button" :disabled="Boolean(cancellingJob)" @click="cancelRecJob(job)">{{ t('cancel') }}</button>
        </li>
      </ul>
    </aside>
  </div>
</section>

<section v-else class="scanner-layout">
  <form class="config-card panel-card" @submit.prevent="startScan">
    <div class="panel-heading compact"><h2>{{ zh ? '扫描设置' : 'Scan Settings' }}</h2></div>
    <div class="device-box" :class="{ connected: device.connected }" role="status">
      <div>
        <strong>{{ checking ? (zh ? '正在检查手机…' : 'Checking phone…') : device.connected ? (zh ? '手机已连接' : 'Phone connected') : (zh ? '手机未连接' : 'Phone disconnected') }}</strong>
        <small v-if="device.error || device.serial">{{ device.error || device.serial }}</small>
      </div>
    </div>
    <button type="button" class="secondary-button wide" :disabled="checking || scanActive || Boolean(scanCommand)" @click="checkDevice">{{ t('connect') }}</button>
    <label v-if="device.targets?.length > 1"><span>{{ zh ? '扫描设备' : 'Scan Device' }}</span>
      <select v-model="device.serial" :disabled="scanActive || Boolean(scanCommand)">
        <option v-for="target in device.targets" :key="target" :value="target">{{ target }}</option>
      </select>
    </label>
    <fieldset class="scan-range" :disabled="scanActive || Boolean(scanCommand)">
      <legend>{{ zh ? '扫描范围' : 'Scan Range' }}</legend>
      <div class="two-cols">
        <label><span>{{ zh ? '起始行' : 'Start Row' }}</span><input v-model.number="startRow" type="number" min="1" required></label>
        <label><span>{{ zh ? '起始列' : 'Start Column' }}</span><input v-model.number="startColumn" type="number" min="1" max="8" required></label>
        <label><span>{{ zh ? '终止行' : 'End Row' }}</span><input v-model.number="endRow" type="number" min="1" required></label>
        <label><span>{{ zh ? '终止列' : 'End Column' }}</span><input v-model.number="endColumn" type="number" min="1" max="8" required></label>
      </div>
    </fieldset>
    <p class="helper scan-capability-hint">{{ zh ? '扫描将同步识别专属名称与异化词条名称。' : 'The scan also identifies exclusive and mutation effect names.' }}</p>
    <div class="button-row">
      <button type="submit" class="primary-button" :disabled="!device.connected || checking || scanActive || Boolean(scanCommand)">{{ t('start') }}</button>
      <button type="button" class="secondary-button danger-outline" :disabled="!['starting', 'scanning'].includes(scan.status) || Boolean(scanCommand)" @click="sendScanCommand('stop')">{{ t('stop') }}</button>
    </div>
  </form>

  <div class="content-panel scan-progress-panel">
    <div class="panel-heading">
      <h2>{{ t('progress') }}</h2>
      <span class="state-tag" :data-status="scan.status" role="status">{{ scanLabel(scan.status) }}</span>
    </div>
    <p v-if="scanPollError" class="notice error" role="alert">{{ scanPollError }}</p>
    <p v-if="scan.error" class="notice error" role="alert">{{ scan.error }}</p>
    <p v-if="scanRetrying" class="notice success" role="status">
      {{ zh ? `检测到短暂中断，正在第 ${scan.retry_count} 次自动恢复；已保存的进度不会重复。` : `A transient interruption was detected. Automatic recovery attempt ${scan.retry_count} is running; saved progress will not be duplicated.` }}
    </p>
    <div v-if="scan.status === 'idle'" class="empty-state">{{ zh ? '在手机上打开装备列表，填写起止行列后开始扫描。' : 'Open the equipment list on your phone and enter the scan range.' }}</div>
    <template v-else>
      <progress class="scan-progress" :value="scanPercent" max="100" :aria-label="t('progress')"></progress>
      <div class="metric-grid">
        <div><small>{{ zh ? '本次已扫描' : 'Scanned This Run' }}</small><strong>{{ scan.session_completed }} / {{ scan.session_total ?? '—' }}</strong></div>
        <div><small>{{ zh ? '行 / 列' : 'Row / Column' }}</small><strong>{{ scan.row ? `${scan.row} / ${scan.column}` : '—' }}</strong></div>
        <div><small>{{ zh ? '用时' : 'Elapsed' }}</small><strong>{{ sec(scan.elapsed_seconds) }}</strong></div>
        <div><small>{{ zh ? '平均每件' : 'Time per Item' }}</small><strong>{{ sec(scan.average_seconds) }}</strong></div>
      </div>
      <template v-if="scanComplete">
        <div class="import-grid">
          <div><strong>{{ scan.new_count }}</strong><small>{{ zh ? '新入库' : 'New' }}</small></div>
          <div><strong>{{ scan.duplicate_count }}</strong><small>{{ zh ? '重复' : 'Duplicates' }}</small></div>
          <div><strong>{{ scan.updated_count }}</strong><small>{{ zh ? '已更新' : 'Updated' }}</small></div>
        </div>
        <div class="panel-actions"><a class="secondary-button" href="#/equipment">{{ zh ? '查看装备库' : 'View Inventory' }}</a></div>
      </template>
    </template>
  </div>
</section>
</main>


<div v-if="selectedBuild" class="modal-backdrop" @click.self="selectedBuild=null"><section class="editor-modal build-detail-modal"><header><h2>{{zh?'配装详情':'Build Details'}} #{{selectedBuild.rank}}</h2><button @click="selectedBuild=null">×</button></header><div class="build-detail-summary"><span>{{recIsOutputResult?t('ed60'):(zh?'角色评分':'Role Score')}} <strong>{{n(recScore(selectedBuild),recIsOutputResult?0:3)}}</strong></span><span v-if="recIsOutputResult">{{t('actual60')}} <strong>{{n(selectedBuild.actual_60s?.mean,0)}}</strong></span><span v-for="x in recPanelStats(selectedBuild)" :key="x"><strong>{{x}}</strong></span><span v-if="selectedBuild.equipment_projection?.locked_substat_percentile!=null">{{zh?'未解锁副词条':'Locked sub-stats'}} <strong>P{{Math.round(selectedBuild.equipment_projection.locked_substat_percentile*100)}}</strong></span><span v-if="selectedBuild.active_set_names?.length">{{zh?'最终套装':'Final Sets'}} <strong>{{selectedBuild.active_set_names.map(term).join(' + ')}}</strong></span></div>
<div v-if="Array.isArray(selectedBuild.enhancement_recommendations)" class="detail-enhancement-plan">
  <div class="detail-enhancement-head">
    <div><strong>{{ zh ? '强化建议（直接拉满）' : 'Upgrade Plan (Direct to Cap)' }}</strong><small>{{ enhancementMethodLabel(selectedBuild) }}</small></div>
    <span>{{ zh ? '推荐即直接拉满' : 'Direct to enhancement cap' }}</span>
  </div>
  <p v-if="!selectedBuild.enhancement_recommendations.length" class="enhancement-all-cap">{{ selectedBuild.enhancement_recommendation_meta?.all_at_cap ? (zh ? '这套配装已全部达到强化上限。' : 'Every item in this build is already at its enhancement cap.') : (zh ? '部分装备缺少强化等级，暂时无法估算。' : 'Some enhancement levels are missing, so no estimate is available.') }}</p>
  <div v-else class="enhancement-priority-list compact">
    <article v-for="item in selectedBuild.enhancement_recommendations" :key="item.item_id">
      <span class="enhancement-rank">{{ item.rank }}</span>
      <div class="enhancement-copy">
        <strong>{{ enhancementItemLabel(item) }}</strong>
        <small>{{ zh ? '预计提升' : 'Estimated gain' }} {{ enhancementGainText(item) }}</small>
      </div>
      <span class="enhancement-jump"><small>当前 +{{ item.current_level }}</small><b>推荐拉满 +{{ item.target_level }}</b></span>
    </article>
  </div>
</div><div class="detail-gear-list"><article v-for="id in selectedBuild.item_ids" :key="id"><header><strong>{{buildLabel(id)}}</strong><span>+{{buildGear(id).enhancement_level??0}}<template v-if="projectedLevel(selectedBuild,id)!=null"> → +{{projectedLevel(selectedBuild,id)}}</template></span></header><div v-if="hasEquipmentTraits(buildGear(id))" class="equipment-traits detail-traits"><span v-if="hasExclusiveTrait(buildGear(id))" class="trait-chip exclusive"><small>{{ exclusiveKindLabel(buildGear(id)) }}</small><strong>{{ term(buildGear(id).team_exclusive_name || buildGear(id).exclusive_target) || '—' }}</strong></span><span v-if="hasMutationTrait(buildGear(id))" class="trait-chip mutation"><small>{{ zh ? '异化词条' : 'Mutation' }}</small><strong>{{ term(buildGear(id).mutation_effect_name) || (zh ? '待补录' : 'Pending') }}</strong></span></div><p v-if="buildAscension(selectedBuild,id)"><strong>{{zh?'建议升华':'Ascend'}}：{{term(buildAscension(selectedBuild,id).from_set_name)||buildAscension(selectedBuild,id).from_set_id}} → {{term(buildAscension(selectedBuild,id).to_set_name)||buildAscension(selectedBuild,id).to_set_id}}</strong></p><p>{{zh?'当前主词条':'Current Main Stat'}}：{{statLabel(mainStat(buildGear(id)))}}</p><p v-if="projectedMainStat(selectedBuild,id)">{{zh?'计算主词条':'Calculated Main Stat'}}：{{projectedStatLabel(projectedMainStat(selectedBuild,id))}}</p><p>{{zh?'当前副词条':'Current Sub Stats'}}：{{subStats(buildGear(id)).map(statLabel).join(' · ')||'—'}}</p><p v-if="projectedSubStats(selectedBuild,id).length">{{zh?'计算副词条':'Calculated Sub Stats'}}：{{projectedSubStats(selectedBuild,id).map(projectedStatLabel).join(' · ')}}</p><small>{{term(buildGear(id).quality_name)||buildGear(id).quality_id}} · {{zh?'计算套装':'Calculated Set'}}：{{buildFinalSetLabel(selectedBuild,id)}}<template v-if="buildProjection(selectedBuild,id)?.uses_current_main_fallback"> · {{zh?'主词条使用当前强化值':'Main stat uses current-level fallback'}}</template></small></article></div><footer><div class="build-detail-actions"><button class="secondary-button danger-outline" :disabled="buildAvailabilityBusy" @click="cancelSelectedBuild">{{buildAvailabilityBusy?'…':(zh?'一键取消配装':'Exclude this build')}}</button><button class="secondary-button" @click="selectedBuild=null">{{zh?'关闭':'Close'}}</button></div></footer></section></div>

<div v-if="resourceEditor.open" class="modal-backdrop" @click.self="resourceEditor.open=false"><section class="editor-modal"><header><h2>{{resourceEditor.mode==='create'?t('add'):t('edit')}} {{term(resourceMeta?.title)}}</h2><button @click="resourceEditor.open=false">×</button></header><div class="form-grid"><label v-for="f in resource.fields" :key="f.name" :class="{wide:f.type==='textarea'}"><span>{{term(f.label)}}</span><input v-if="f.type==='text'||!f.type" v-model="resourceEditor.form[f.name]" :disabled="resourceEditor.mode==='edit'&&f.readonly_on_edit"><input v-else-if="f.type==='number'" v-model="resourceEditor.form[f.name]" type="number" step="any"><textarea v-else-if="f.type==='textarea'" v-model="resourceEditor.form[f.name]" rows="3"></textarea><label v-else-if="f.type==='boolean'" class="switch"><input v-model="resourceEditor.form[f.name]" type="checkbox"><i></i><b>{{resourceEditor.form[f.name]?(zh?'是':'Yes'):(zh?'否':'No')}}</b></label></label></div><footer><button class="secondary-button" @click="resourceEditor.open=false">{{t('cancel')}}</button><button class="primary-button" @click="saveResource">{{t('save')}}</button></footer></section></div>

<div v-if="equipmentEditor.open" class="modal-backdrop" @click.self="equipmentEditor.open=false"><section class="editor-modal equipment-editor" role="dialog" aria-modal="true" :aria-label="zh ? '装备编辑' : 'Equipment editor'"><header><h2>{{equipmentEditor.mode==='create'?t('add'):`${t('edit')} #${equipmentEditor.seq||'—'}`}}</h2><button @click="equipmentEditor.open=false">×</button></header><p v-if="equipmentEditorError" class="notice error" role="alert">{{ equipmentEditorError }}</p><div v-if="equipmentEditor.form && hasEquipmentTraits(equipmentEditor.form)" class="trait-section"><strong>{{ zh ? '扫描特性' : 'Scanned Traits' }}</strong><div class="equipment-traits"><span v-if="hasExclusiveTrait(equipmentEditor.form)" class="trait-chip exclusive"><small>{{ exclusiveKindLabel(equipmentEditor.form) }}</small><strong>{{ term(equipmentEditor.form.team_exclusive_name || equipmentEditor.form.exclusive_target) || '—' }}</strong></span><span v-if="hasMutationTrait(equipmentEditor.form)" class="trait-chip mutation"><small>{{ zh ? '异化词条' : 'Mutation' }}</small><strong>{{ term(equipmentEditor.form.mutation_effect_name) || (zh ? '待补录' : 'Pending') }}</strong></span></div><small>{{ zh ? '专属与异化词条名称由手机扫描识别，当前为只读展示。' : 'Exclusive and mutation names come from the phone scan and are read-only.' }}</small></div><div v-if="equipmentEditor.form" class="form-grid"><label><span>{{t('slot')}}</span><select v-model="equipmentEditor.form.slot_id"><option v-for="x in slotOptions" :key="x.slot_id" :value="x.slot_id">{{pair(SLOT,x.slot_id,x.slot_name)}}</option></select></label><label><span>{{t('set')}}</span><select v-model="equipmentEditor.form.set_id"><option v-for="x in setOptions" :key="x.set_id" :value="x.set_id">{{term(x.set_name)}}</option></select></label><label><span>{{t('quality')}}</span><select v-model="equipmentEditor.form.quality_id"><option v-for="x in qualityOptions" :key="x.quality_id" :value="x.quality_id">{{pair(QUALITY,x.quality_id,x.quality_name)}}</option></select></label><label><span>{{t('level')}}</span><input v-model.number="equipmentEditor.form.enhancement_level" type="number" min="0" max="16"></label><label><span>{{zh?'可参与配装':'Available'}}</span><label class="switch"><input v-model="equipmentEditor.form.available" type="checkbox"><i></i><b>{{equipmentEditor.form.available?(zh?'是':'Yes'):(zh?'否':'No')}}</b></label></label><label><span>{{zh?'锁定':'Locked'}}</span><label class="switch"><input v-model="equipmentEditor.form.locked" type="checkbox"><i></i><b>{{equipmentEditor.form.locked?(zh?'是':'Yes'):(zh?'否':'No')}}</b></label></label><label class="wide"><span>{{zh?'备注':'Notes'}}</span><textarea v-model="equipmentEditor.form.notes" rows="2"></textarea></label></div><div v-if="equipmentEditor.form" class="stats-editor"><div class="stats-head"><strong>{{zh?'装备词条':'Equipment Stats'}}</strong><span>{{ zh ? '未解锁的副词条可留空数值。' : 'Leave values blank for locked sub-stats.' }}</span></div><div v-for="(s,i) in equipmentEditor.form.stats" :key="i" class="stat-edit-row"><strong>{{i===0?t('main'):`${t('sub')} ${i}`}}</strong><select v-model="s.stat_type"><option value="">—</option><option v-for="x in statOptions" :key="x.stat_type" :value="x.stat_type">{{pair(STAT,x.stat_type,x.stat_name)}}</option></select><input v-model="s.stat_value" type="number" step="any"><select v-if="i>0" v-model="s.roll_grade_id"><option value="">—</option><option v-for="x in rollOptions" :key="x.roll_grade_id" :value="x.roll_grade_id">{{term(x.roll_grade_name)}}</option></select><span v-else></span><span class="stat-lock-label">{{ i === 0 || (s.stat_value !== null && s.stat_value !== '') ? (zh ? '已解锁' : 'Unlocked') : (zh ? '未解锁' : 'Locked') }}</span></div></div><footer><button class="secondary-button" @click="equipmentEditor.open=false">{{t('cancel')}}</button><button class="primary-button" :disabled="savingEquipment" @click="saveEquipment">{{t('save')}}</button></footer></section></div>
</div>
</template>
