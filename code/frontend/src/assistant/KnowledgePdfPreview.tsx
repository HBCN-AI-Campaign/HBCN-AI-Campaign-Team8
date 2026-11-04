import {useEffect,useRef,useState} from 'react'
import {Alert,Button,Space} from 'antd'
import * as pdfjs from 'pdfjs-dist'
import PdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import type {PDFDocumentProxy,RenderTask} from 'pdfjs-dist'

// Same PDF.js and Vite worker already used by PdfSourceViewer.
pdfjs.GlobalWorkerOptions.workerSrc=PdfWorker

export function KnowledgePdfPreview({url,initialPage=1}:{url:string;initialPage?:number}){
 const canvas=useRef<HTMLCanvasElement>(null)
 const [document,setDocument]=useState<PDFDocumentProxy|null>(null)
 const [page,setPage]=useState(initialPage),[error,setError]=useState(''),[busy,setBusy]=useState(true),[version,setVersion]=useState(0)
 useEffect(()=>{
   let active=true
   setDocument(null);setError('');setBusy(true)
   const task=pdfjs.getDocument({url})
   const timer=setTimeout(()=>{if(active){setError('PDF 读取超时，请重试预览或下载原件。');setBusy(false);void task.destroy()}},30000)
   void task.promise.then(doc=>{if(active){clearTimeout(timer);setPage(Math.max(1,Math.min(initialPage,doc.numPages)));setDocument(doc)}},cause=>{if(active){clearTimeout(timer);setError(cause instanceof Error?cause.message:'PDF 无法读取，请下载原件查看。');setBusy(false)}})
   return()=>{active=false;clearTimeout(timer);void task.destroy()}
 },[url,initialPage,version])
 useEffect(()=>{
   if(!document)return
   let active=true,render:RenderTask|undefined
   setBusy(true);setError('')
   const timer=setTimeout(()=>{if(active){setError('PDF 页面渲染超时，请重试预览或下载原件。');setBusy(false);render?.cancel();active=false}},30000)
   void (async()=>{
     try{
       const pdfPage=await document.getPage(page)
       if(!active||!canvas.current)return
       const target=canvas.current,viewport=pdfPage.getViewport({scale:1.5})
       target.width=viewport.width;target.height=viewport.height
       const context=target.getContext('2d')
       if(!context)throw new Error('浏览器无法创建 PDF 画布，请下载原件查看。')
       render=pdfPage.render({canvasContext:context,viewport})
       await render.promise
     }catch(cause){if(active)setError(cause instanceof Error?cause.message:'PDF 页面渲染失败')}
     finally{clearTimeout(timer);if(active)setBusy(false)}
   })()
   return()=>{active=false;clearTimeout(timer);render?.cancel()}
 },[document,page])
 return <div aria-label="PDF 原件预览">
   <Space wrap style={{padding:8}}>
     <Button size="small" disabled={!document||busy||page<=1} onClick={()=>setPage(p=>p-1)}>上一页</Button>
     <span aria-live="polite">{document?`第 ${page} / ${document.numPages} 页`:'正在打开 PDF'}</span>
     <Button size="small" disabled={!document||busy||page>=document.numPages} onClick={()=>setPage(p=>p+1)}>下一页</Button>
   </Space>
   {busy&&<div role="status">正在渲染原件页面…</div>}
   {error&&<Alert type="error" message={error} action={<Button size="small" onClick={()=>setVersion(v=>v+1)}>重试预览</Button>}/>}
   <canvas ref={canvas} aria-label={`PDF 原件第 ${page} 页`} style={{display:busy||error?'none':'block',width:'100%',height:'auto'}}/>
 </div>
}
