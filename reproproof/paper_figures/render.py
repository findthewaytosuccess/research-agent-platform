"""Same-Figure vector exports and raw Matplotlib call/Artist capture."""
import ast
import copy
import hashlib
import json
import math
from pathlib import Path
import re
from .contracts import FigureFailure,POLICY,save,digest

PALETTE=['#247BA0','#D1495B','#3A7D44','#9067A7','#CC8B23','#435B82','#8D5A45','#218E91']

def style_config(value=None):
    s={'font_family':'Times New Roman','font_size':8,'line_width':1.2,'width_inches':6.8,'height_inches':4.8,
       'legend':'best','columns':2,'palette':{},'wspace':.35,'hspace':.45,'dpi':180}
    value=value or {}
    if not isinstance(value,dict) or set(value)-set(s):raise FigureFailure('invalid_style','Unknown style fields.')
    s.update(value)
    for k,lo,hi in [('font_size',6,24),('line_width',.3,5),('width_inches',2,14),('height_inches',2,18),('dpi',72,600),('columns',1,4),('wspace',.1,2),('hspace',.1,2)]:
        if type(s[k]) not in (int,float) or not math.isfinite(s[k]) or not lo<=s[k]<=hi:raise FigureFailure('invalid_style','Invalid style value: '+k)
    if type(s['columns']) is not int or s['legend'] not in {'best','upper left','upper right','outside','below'}:raise FigureFailure('invalid_style','Unsupported columns or legend location.')
    from matplotlib import font_manager
    try:path=font_manager.findfont(font_manager.FontProperties(family=[s['font_family']]),fallback_to_default=False)
    except (ValueError,TypeError):raise FigureFailure('font_missing','Requested font is not actually available.',font=s['font_family'])
    s['font_file']=path;s['font_sha256']=digest(path)
    s['font_families']=[s['font_family']]
    try:
        cjk=font_manager.findfont(font_manager.FontProperties(family=['SimSun']),fallback_to_default=False)
        s['font_families'].append('SimSun');s['cjk_font_file']=cjk;s['cjk_font_sha256']=digest(cjk)
    except ValueError:pass
    return s

def check_glyphs(style,texts):
    from matplotlib.ft2font import FT2Font
    available=set(FT2Font(style['font_file']).get_charmap())
    if style.get('cjk_font_file'):available.update(FT2Font(style['cjk_font_file']).get_charmap())
    missing=sorted({c for t in texts for c in str(t) if not c.isspace() and ord(c) not in available})
    if missing:raise FigureFailure('font_missing','Declared fonts do not contain required glyphs.',characters=''.join(missing))

def algorithm_style(name,style):
    index=int(hashlib.sha256(name.encode()).hexdigest()[:8],16)
    # Outcome categories must be unambiguous even if their hashes collide.
    reserved={'win':'#3A7D44','tie':'#777777','loss':'#D1495B'}
    color=style['palette'].get(name,reserved.get(name,PALETTE[index%len(PALETTE)]))
    if not isinstance(color,str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}',color):raise FigureFailure('invalid_style','Colors must be explicit #RRGGBB values.')
    return {'color':color,'marker':['o','s','^','D'][index%4],'linestyle':['-','--','-.',':'][(index//4)%4]}

def restricted_program(code,emit):
    """A small Python call program: emit(panel_id, series_id), never arbitrary Python."""
    if not isinstance(code,str) or len(code)>12000:raise FigureFailure('code_rejected','Generated program exceeds size budget.')
    tree=ast.parse(code)
    for node in ast.walk(tree):
        if not isinstance(node,(ast.Module,ast.Expr,ast.Call,ast.Name,ast.Load,ast.Constant)):raise FigureFailure('code_rejected','Special plots use only emit(panel_id, series_id) calls; unrestricted Python is not executed.')
        if isinstance(node,ast.Call) and (not isinstance(node.func,ast.Name) or node.func.id!='emit' or len(node.args)!=2 or node.keywords or any(not isinstance(x,ast.Constant) or not isinstance(x.value,str) for x in node.args)):
            raise FigureFailure('code_rejected','Invalid drawing call.')
        if isinstance(node,ast.Name) and node.id!='emit':raise FigureFailure('code_rejected','Unknown capability in drawing program.')
    exec(compile(tree,'<registered-drawing-program>','exec'),{'__builtins__':{},'emit':emit},{})

def render(prepared,out,run_id,custom_program=None,fault=None):
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib import rc_context,cbook
    panels=prepared['panels'];style=style_config(prepared.get('style'));out=Path(out)
    check_glyphs(style,[v for p in panels for v in [p['title'],p['x_label'],p['y_label'],*[s['label'] for s in p['series']],*[k for s in p['series'] for k in s['x_keys']]]])
    if not panels:raise FigureFailure('empty_plot','No valid panels.')
    rows=math.ceil(len(panels)/min(style['columns'],len(panels)));cols=min(style['columns'],len(panels))
    calls=[];captures=[];axis_records=[];bindings={};owned=set();axes={};panel_map={p['id']:p for p in panels};layout_issues=[]
    with rc_context({'font.family':style['font_families'],'font.size':style['font_size'],'axes.labelsize':style['font_size'],
        'axes.titlesize':style['font_size']+1,'legend.fontsize':style['font_size'],'pdf.fonttype':42,'svg.fonttype':'none','text.usetex':False,'path.simplify':False}):
        fig=Figure(figsize=(style['width_inches'],style['height_inches']),dpi=style['dpi'],layout='constrained');FigureCanvasAgg(fig)
        fig.get_layout_engine().set(wspace=style['wspace'],hspace=style['hspace'])
        if prepared.get('data_kind')=='test_fixture':fig.suptitle('TEST FIXTURE — NOT EXPERIMENTAL FINDINGS',fontsize=style['font_size'],color='#666666')
        for i,p in enumerate(panels):
            ax=fig.add_subplot(rows,cols,i+1);ax.set_gid('panel_'+p['id']);axes[p['id']]=ax
            ax.set_title(p['title']);ax.set_xlabel(p['x_label']);ax.set_ylabel(p['y_label'] if p['kind']!='heatmap' else 'Algorithm')
            if p['xscale'] not in {'linear','log'} or p['yscale'] not in {'linear','log'}:raise FigureFailure('invalid_spec','Only linear/log scales are supported.')
            ax.set_xscale(p['xscale']);ax.set_yscale(p['yscale']);ax.grid(True,alpha=.18,linewidth=.5);ax.set_axisbelow(True)
            if p['comparison']['number_type']=='integer' and p['yscale']=='linear':
                from matplotlib.ticker import MaxNLocator
                ax.yaxis.set_major_locator(MaxNLocator(integer=True))
            if p.get('xlim'):ax.set_xlim(p['xlim'])
            if p.get('ylim'):ax.set_ylim(p['ylim'])
            for s in p['series']:bindings[(p['id'],s['id'])]=s
        def emit(pid,sid):
            if (pid,sid) not in bindings:raise FigureFailure('unknown_series','Drawing program requested an unregistered semantic identity.')
            if any(c['panel_id']==pid and c['series_id']==sid for c in calls):raise FigureFailure('duplicate_series','Series was drawn more than once.')
            p=panel_map[pid];s=bindings[(pid,sid)];ax=axes[pid];mapping=algorithm_style(sid,style);x=np.array(s['x'],float);y=np.array(s['y'],float)
            label=s['label'];draw_pid=pid
            if fault=='scale10':y=y*10
            if fault=='swap_labels':label=next((v['label'] for v in p['series'] if v['id']!=sid),label)
            if fault=='swap_panels' and len(panels)>1:
                draw_pid=next(v['id'] for v in panels if v['id']!=pid);ax=axes[draw_pid]
            raw={'panel_id':pid,'series_id':sid,'point_ids':s['point_ids'],'x_keys':s['x_keys'],'x':x.tolist(),'y':y.tolist(),'label':label,'unit':p['unit'],'x_unit':p['x_unit'],
                'lower':s['lower'],'upper':s['upper'],'samples':s['samples'],'aggregation':p['aggregation'],'error_definition':p['error'],'mapping':mapping}
            calls.append(raw);kind=p['kind'];record={**copy.deepcopy(raw),'panel_id':draw_pid,'kind':kind};handles=[]
            if kind in {'line','band'}:
                # Keep algorithm markers on long trajectories as well: a transferred
                # reference palette can contain fewer distinct colours than algorithms.
                # markevery only spaces markers; every raw vertex remains in the line.
                line=ax.plot(x,y,label=label,color=mapping['color'],linestyle=mapping['linestyle'],marker=mapping['marker'],markevery=max(1,len(x)//12),markersize=3,linewidth=style['line_width'])[0]
                handles.append(line);record['_line']=line
                if kind=='band':
                    band=ax.fill_between(x,s['lower'],s['upper'],color=mapping['color'],alpha=.2);handles.append(band);record['_band']=band
            elif kind=='scatter':
                points=ax.scatter(x,y,label=label,color=mapping['color'],marker=mapping['marker'],s=18);handles.append(points);record['_scatter']=points
            elif kind=='grouped_bar':
                index=next(i for i,v in enumerate(p['series']) if v['id']==sid);width=.78/len(p['series']);offset=(index-(len(p['series'])-1)/2)*width
                raw['draw_x']=(x+offset).tolist();record['draw_x']=raw['draw_x']
                bars=ax.bar(x+offset,y,width,label=label,color=mapping['color']);handles.extend(bars.patches);record['_bars']=bars;record['_offset']=offset
            elif kind=='box':
                index=next(i for i,v in enumerate(p['series']) if v['id']==sid);width=.7/len(p['series']);offset=(index-(len(p['series'])-1)/2)*width
                boxes=ax.boxplot(s['samples'],positions=x+offset,widths=width*.85,patch_artist=True,manage_ticks=False)
                record['_offset']=offset;raw['draw_x']=(x+offset).tolist();record['draw_x']=raw['draw_x']
                for item in boxes['boxes']:item.set_facecolor(mapping['color'])
                for values in boxes.values():handles.extend(values)
                record['_box']=boxes;record['_box_label']=label
            elif kind=='heatmap':
                # One mesh per row preserves a stable series identity. No raster panel.
                row=next(i for i,v in enumerate(p['series']) if v['id']==sid)
                mesh=ax.pcolormesh(np.arange(len(x)+1)-.5,[row-.5,row+.5],y.reshape(1,-1),cmap='viridis',shading='flat',rasterized=False,
                    vmin=min(min(v['y']) for v in p['series']),vmax=max(max(v['y']) for v in p['series']))
                handles.append(mesh);record['_mesh']=mesh;record['_row']=row
                ax.set_yticks(range(len(p['series'])),[v['label'] for v in p['series']])
            if s['lower'] and kind!='band':
                errors=ax.errorbar(raw.get('draw_x',x),y,yerr=[y-np.array(s['lower']),np.array(s['upper'])-y],fmt='none',ecolor=mapping['color'],capsize=2)
                record['_errors']=errors
                handles.extend(errors.lines[1]);handles.extend(errors.lines[2])
            for index,handle in enumerate(handles):handle.set_gid(pid+'::'+sid+'::artist'+str(index));owned.add(id(handle))
            captures.append(record)
        if custom_program is not None:restricted_program(custom_program,emit)
        else:
            for p in panels:
                for s in p['series']:
                    if fault!='empty':emit(p['id'],s['id'])
        for p in panels:
            ax=axes[p['id']]
            if p['series'] and p['kind']!='scatter':
                first=p['series'][0]
                if len(first['x_keys'])<=24:ax.set_xticks(first['x'],first['x_keys'],rotation=0)
            if p['kind'] not in {'heatmap','box'}:
                location=p.get('legend') or style['legend']
                if location=='outside':ax.legend(loc='upper left',bbox_to_anchor=(1.01,1),borderaxespad=0)
                elif location=='below':ax.legend(loc='upper center',bbox_to_anchor=(.5,-.22),ncol=min(2,len(p['series'])),borderaxespad=0)
                else:ax.legend(loc=location)
            if p['kind']=='box':
                from matplotlib.patches import Patch
                ax.legend(handles=[Patch(facecolor=algorithm_style(s['id'],style)['color'],label=s['label']) for s in p['series']],loc='best')
            if p['kind']=='heatmap':
                mesh=next((c['_mesh'] for c in captures if c['panel_id']==p['id'] and '_mesh' in c),None)
                if mesh is not None:
                    colorbar=fig.colorbar(mesh,ax=ax,label=p['y_label'])
                    # Matplotlib rasterizes dense colourbar solids by default,
                    # even when the actual heatmap mesh was explicitly vector.
                    if colorbar.solids is not None:colorbar.solids.set_rasterized(False)
        fig.canvas.draw();renderer=fig.canvas.get_renderer();elements=[]
        for p in panels:
            ax=axes[p['id']];legend=ax.get_legend();legends=[t.get_text() for t in legend.get_texts()] if legend else []
            elements.append({'element_id':p['id']+'.axes','bbox_pixels':list(map(float,ax.get_window_extent(renderer).bounds))})
            axis_records.append({'panel_id':p['id'],'title':ax.get_title(),'x_label':ax.get_xlabel(),'y_label':ax.get_ylabel(),
                'xscale':ax.get_xscale(),'yscale':ax.get_yscale(),'xlim':list(ax.get_xlim()),'ylim':list(ax.get_ylim()),'legend':legends,
                'series_labels': [t.get_text() for t in ax.get_yticklabels()] if p['kind']=='heatmap' else legends})
            if legend:
                box=legend.get_window_extent(renderer)
                elements.append({'element_id':p['id']+'.legend','bbox_pixels':list(map(float,box.bounds))})
                for c in captures:
                    if c['panel_id']==p['id'] and c['kind'] not in {'box','heatmap'}:
                        pts=ax.transData.transform(list(zip(c['x'],c['y'])))
                        if any(box.contains(*v) for v in pts):layout_issues.append({'element_id':p['id']+'.legend','severity':'warning','rule':'legend_overlaps_data','repair':{'legend':'outside'}})
            visible_ticks=[]
            for axis,limits in ((ax.xaxis,ax.get_xlim()),(ax.yaxis,ax.get_ylim())):
                for tick in axis.get_major_ticks():
                    if min(limits)<=tick.get_loc()<=max(limits):visible_ticks.extend(t for t in (tick.label1,tick.label2) if t.get_visible())
            for j,t in enumerate([ax.title,ax.xaxis.label,ax.yaxis.label,*visible_ticks]):
                b=t.get_window_extent(renderer)
                if b.x0<-.5 or b.y0<-.5 or b.x1>fig.bbox.width+.5 or b.y1>fig.bbox.height+.5:
                    repair={'height_inches':min(18,round(style['height_inches']*1.3,2))} if (b.y0<-.5 or b.y1>fig.bbox.height+.5) and style['height_inches']<18 else {}
                    layout_issues.append({'element_id':p['id']+'.text.'+str(j),'severity':'critical','rule':'outside_canvas','bbox':list(map(float,b.bounds)),'repair':repair})
        observed=[]
        for c in captures:
            from matplotlib.colors import to_hex
            row={k:v for k,v in c.items() if not k.startswith('_')}
            color=c['_line'].get_color() if '_line' in c else c['_scatter'].get_facecolors()[0] if '_scatter' in c else c['_bars'].patches[0].get_facecolor() if '_bars' in c else c['_box']['boxes'][0].get_facecolor() if '_box' in c else None
            if color is not None:row['actual_color']=to_hex(color)
            if '_line' in c:
                row['x']=list(map(float,c['_line'].get_xdata()));row['y']=list(map(float,c['_line'].get_ydata()));row['label']=c['_line'].get_label()
                row['actual_marker']=c['_line'].get_marker();row['actual_linestyle']=c['_line'].get_linestyle();row['marker_every']=c['_line'].get_markevery()
            if '_scatter' in c:
                xy=c['_scatter'].get_offsets();row['x']=xy[:,0].tolist();row['y']=xy[:,1].tolist();row['label']=c['_scatter'].get_label()
            if '_bars' in c:
                row['x']=[v.get_x()+v.get_width()/2-c['_offset'] for v in c['_bars'].patches];row['y']=[v.get_height() for v in c['_bars'].patches];row['label']=c['_bars'].get_label()
                row['baseline']=[float(v.get_y()) for v in c['_bars'].patches];row['draw_x']=[float(v.get_x()+v.get_width()/2) for v in c['_bars'].patches]
            if '_band' in c:
                vertices=np.vstack([v.vertices for v in c['_band'].get_paths()]);row['lower']=[];row['upper']=[]
                for x in row['x']:
                    values=vertices[np.isclose(vertices[:,0],x,atol=1e-12,rtol=0),1];row['lower'].append(float(values.min()));row['upper'].append(float(values.max()))
            if '_errors' in c:
                segments=c['_errors'].lines[2][0].get_segments();row['lower']=[float(v[:,1].min()) for v in segments];row['upper']=[float(v[:,1].max()) for v in segments]
                row['error_x']=[float(v[0,0]) for v in segments]
            if '_mesh' in c:
                row['y']=c['_mesh'].get_array().reshape(-1).tolist();row['label']=axes[c['panel_id']].get_yticklabels()[c['_row']].get_text()
                row['color_limits']=list(map(float,c['_mesh'].get_clim()));row['colormap']=c['_mesh'].get_cmap().name
                coordinates=c['_mesh'].get_coordinates();row['x']=((coordinates[0,:-1,0]+coordinates[0,1:,0])/2).tolist()
            if '_box' in c:
                row['x']=[float(np.mean(v.get_xdata()))-c['_offset'] for v in c['_box']['medians']]
                row['box_summaries']=[{'median':float(v.get_ydata()[0]),'q1':float(c['_box']['boxes'][i].get_path().vertices[:,1].min()),
                    'q3':float(c['_box']['boxes'][i].get_path().vertices[:,1].max()),'whisker_low':float(min(c['_box']['whiskers'][2*i].get_ydata())),
                    'whisker_high':float(max(c['_box']['whiskers'][2*i+1].get_ydata())),'fliers':sorted(map(float,c['_box']['fliers'][i].get_ydata()))} for i,v in enumerate(c['_box']['medians'])]
            observed.append(row)
        unknown=[]
        for pid,ax in axes.items():
            unknown += [{'panel_id':pid,'type':type(v).__name__} for v in [*ax.lines,*ax.collections,*ax.patches,*ax.images] if id(v) not in owned]
        for ext in ('pdf','png','svg'):fig.savefig(out/('figure.'+ext),dpi=style['dpi'])
        save(out/'element-map.json',{'coordinate_system':'display pixels, origin bottom-left','figure_pixels':[float(fig.bbox.width),float(fig.bbox.height)],'elements':elements,'point_identity_location':'render-calls.json / point_ids aligned to x,y; no sampling or normalization'})
        save(out/'render-calls.json',calls);save(out/'artist-data.json',{'series':observed,'axes':axis_records,'unknown_artists':unknown,'raw_before_normalization':True})
        save(out/'layout-review.json',{'status':'needs_review' if layout_issues else 'passed','issues':layout_issues,'mode':'measured_geometry','human_review_required':True})
        save(out/'render-manifest.json',{'run_id':run_id,'policy':POLICY,'export_origin':'same_matplotlib_figure','all_vector':not any(ax.images for ax in axes.values()),
            'bitmap_panels':[pid for pid,ax in axes.items() if ax.images],'style':style,'files':{n:digest(out/n) for n in ['figure.pdf','figure.png','figure.svg','render-calls.json','artist-data.json']}})

def verify(prepared,calls,captured):
    """Absolute, semantic identity comparisons; no normalization or optimal matching."""
    import numpy as np
    issues=[];expected={(p['id'],s['id']):(p,s) for p in prepared['panels'] for s in p['series']}
    style=style_config(prepared.get('style'))
    def fail(code,key,**detail):issues.append({'rule':code,'element_id':'::'.join(key),'severity':'critical',**detail})
    def arrays(a,b,p):
        if len(a)!=len(b):return False
        t=p['comparison']
        return all(math.isfinite(float(v)) and (v==w if t['number_type']=='integer' else abs(v-w)<=t['atol']+t['rtol']*abs(w)) for v,w in zip(a,b))
    for label,records in [('call',calls),('artist',captured.get('series',[]))]:
        keys=[(r.get('panel_id'),r.get('series_id')) for r in records]
        if not records:fail('empty_capture',(label,''));continue
        if len(set(keys))!=len(keys):fail('duplicate_capture',(label,''))
        for key in set(expected)-set(keys):fail('missing_series',key,capture=label)
        for key in set(keys)-set(expected):fail('unexpected_series',key,capture=label)
        for record in records:
            key=(record['panel_id'],record['series_id'])
            if key not in expected:continue
            p,s=expected[key]
            if label=='artist' and record.get('kind')!=p['kind']:fail('panel_artist_kind_mismatch',key)
            mapping=algorithm_style(s['id'],style)
            if record.get('mapping')!=mapping:fail('algorithm_style_binding_mismatch',key)
            if label=='artist' and p['kind']!='heatmap' and record.get('actual_color')!=mapping['color'].lower():fail('artist_color_mapping_mismatch',key)
            if label=='artist' and p['kind'] in {'line','band'} and (record.get('actual_marker')!=mapping['marker'] or record.get('actual_linestyle')!=mapping['linestyle']):fail('artist_line_style_mapping_mismatch',key)
            if label=='artist' and p['kind']=='heatmap':
                expected_limits=[min(min(v['y']) for v in p['series']),max(max(v['y']) for v in p['series'])]
                if record.get('color_limits')!=expected_limits or record.get('colormap')!='viridis':fail('heatmap_color_scale_mismatch',key)
            for field,wanted in [('point_ids',s['point_ids']),('x_keys',s['x_keys']),('label',s['label']),('unit',p['unit']),('x_unit',p['x_unit']),('aggregation',p['aggregation']),('error_definition',p['error'])]:
                if record.get(field)!=wanted:fail(field+'_mismatch',key,capture=label)
            for field in ['x','y','lower','upper']:
                a,b=record.get(field,[]),s.get(field,[])
                equal=(len(a)==len(b) and all(abs(v-w)<=1e-10 for v,w in zip(a,b))) if field=='x' and label=='artist' and p['kind'] in {'box','grouped_bar'} else arrays(a,b,p)
                if not equal:fail(field+'_values_mismatch',key,capture=label)
            if label=='artist' and p['kind']=='grouped_bar' and any(v!=0 for v in record.get('baseline',[])):fail('bar_baseline_mismatch',key)
            if label=='artist' and s['lower'] and p['kind']!='band':
                if len(record.get('error_x',[]))!=len(s['x']) or any(abs(a-b)>1e-10 for a,b in zip(record.get('error_x',[]),record.get('draw_x',s['x']))):fail('errorbar_x_mismatch',key)
            if p['kind']=='box':
                if record.get('samples')!=s['samples']:fail('raw_box_samples_mismatch',key)
                if label=='artist':
                    wanted=[]
                    for samples in s['samples']:
                        q1,q3=map(float,np.percentile(samples,[25,75]));iqr=q3-q1
                        inside=[v for v in samples if q1-1.5*iqr<=v<=q3+1.5*iqr]
                        lo=min(inside) if inside else q1;hi=max(inside) if inside else q3
                        wanted.append({'q1':q1,'median':float(np.median(samples)),'q3':q3,'whisker_low':lo,'whisker_high':hi,'fliers':sorted(v for v in samples if v<lo or v>hi)})
                    actual=record.get('box_summaries',[])
                    if len(wanted)!=len(actual) or any(not arrays([a[k] for k in ['q1','median','q3','whisker_low','whisker_high']],[b[k] for k in ['q1','median','q3','whisker_low','whisker_high']],p) or not arrays(a['fliers'],b['fliers'],p) for a,b in zip(actual,wanted)):fail('box_summary_mismatch',key)
    if captured.get('unknown_artists'):fail('uncovered_artists',('figure',''),objects=captured['unknown_artists'])
    axes={v['panel_id']:v for v in captured.get('axes',[])}
    for p in prepared['panels']:
        key=(p['id'],'axes');ax=axes.get(p['id'])
        if not ax:fail('missing_axes',key);continue
        for field in ['title','x_label','xscale','yscale']:
            if ax.get(field)!=p[field]:fail(field+'_mismatch',key)
        if p['kind']!='heatmap' and ax.get('y_label')!=p['y_label']:fail('unit_label_mismatch',key)
        labels=[s['label'] for s in p['series']]
        if ax.get('series_labels')!=labels:fail('legend_or_matrix_labels_mismatch',key)
        for coord in ('x','y'):
            bounds=ax[coord+'lim'];values=[v for s in p['series'] for v in (s['lower']+s['upper'] if coord=='y' and s['lower'] else s[coord])]
            if p['kind']=='heatmap' and coord=='y':continue
            if any(v<min(bounds)-1e-10 or v>max(bounds)+1e-10 for v in values):fail('display_range_crops_data',key,coordinate=coord)
            if p[coord+'scale']=='log' and any(v<=0 for v in values):fail('invalid_log_values',key,coordinate=coord)
            if p.get(coord+'lim') and any(abs(a-b)>1e-10 for a,b in zip(bounds,p[coord+'lim'])):fail('display_range_mismatch',key)
    return {'status':'failed' if issues else 'passed','issues':issues,'expected_series':len(expected),
            'captured_series':len(captured.get('series',[])),'coverage':'complete_supported_artists' if not issues else 'failed_or_incomplete',
            'normalization':False,'optimal_matching':False,'interpolation':False}
