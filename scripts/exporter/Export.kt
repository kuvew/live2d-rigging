// Convert a layered rig to the public PSD2Live scene interface. Run via export.py.
import io.github.psd2live.format.model.*
import io.github.psd2live.format.compile.ExportOptions
import io.github.psd2live.targets.cubism.Cmo3Target
import io.github.psd2live.targets.cubism.Moc3Target
import io.github.psd2live.targets.cubism.cmo3.Cmo3Import
import io.github.psd2live.targets.cubism.cmo3.format.Cmo3
import io.github.psd2live.targets.cubism.cmo3.format.model.custom.CModelSource
import io.github.psd2live.targets.cubism.cmo3.format.model.gen.CPhysicsSettingsSourceSet
import io.github.psd2live.targets.cubism.cmo3.format.model.gen.CPhysicsSettingsSource
import kotlinx.serialization.json.*
import java.io.File

typealias Obj = JsonObject
fun Obj.getS(k:String) = getValue(k).jsonPrimitive.content
fun Obj.f(k:String) = getValue(k).jsonPrimitive.float
fun Obj.i(k:String) = getValue(k).jsonPrimitive.int
fun Obj.items(k:String) = get(k)?.jsonArray.orEmpty()
fun Obj.objs(k:String) = items(k).map{ it.jsonObject }
fun Obj.strings(k:String) = items(k).map{ it.jsonPrimitive.content }
fun Obj.floats(k:String) = Floats.wrap(items(k).map{it.jsonPrimitive.float}.toFloatArray())
fun Obj.ints(k:String) = Ints.wrap(items(k).map{it.jsonPrimitive.int}.toIntArray())
fun Obj.p() = get("parent")?.jsonPrimitive?.contentOrNull
fun <T> Obj.grid(read:(Obj)->T) = KeyGrid(
    objs("axes").map{KeyAxis(it.getS("id"),it.floats("keys"))},
    objs("cells").map{KeyCell(it.ints("at"),read(it))})
fun Obj.bool(k:String) = get(k)?.jsonPrimitive?.booleanOrNull == true
fun Obj.anim():Clip {
    val slug=getS("id")
    val curves=objs("curves").map { c ->
        val frames=c.items("frames").map { k -> k.jsonArray.map{it.jsonPrimitive.float} }
        require(frames.isNotEmpty() && frames.all { it.size == 2 || it.size == 6 }) {
            "Expected [time, value] or [time, value, t1, v1, t2, v2] in clip $slug"
        }
        val segs = frames.drop(1).map { a ->
            if(a.size == 6) CurveSegment.Bezier(a[2],a[3],a[4],a[5],a[0],a[1])
            else CurveSegment.Linear(a[0],a[1])
        }
        Curve(c.getS("id"),frames[0][0],frames[0][1],segs)
    }
    return Clip(slug,slug,getS("group"),slug,f("duration"),30f,bool("loop"),f("fadeIn"),f("fadeOut"),curves)
}
fun Obj.sim() = PhysicsGroup(getS("id"),getS("name"),
    objs("inputs").map{PhysicsInput(it.getS("id"),it.f("weight"),PhysicsSource.valueOf(it.getS("source")),it.bool("reflect"))},
    objs("outputs").map{PhysicsOutput(it.getS("id"),it.i("vertex"),it.f("scale"),it.f("weight"),PhysicsSource.valueOf(it.getS("source")),it.bool("reflect"))},
    objs("segments").map{PhysicsSegment(it.f("length"),it.f("mobility"),it.f("delay"),it.f("acceleration"))},
    PhysicsNormalization(-10f,0f,10f,-30f,0f,30f))
fun Obj.expression() = ExpressionIR(getS("id"),getS("id"),f("fadeIn"),f("fadeOut"),
    objs("values").map{ ExpressionParameter(it.getS("id"), ExpressionBlend.valueOf(it.getS("mode")),it.f("v"))})
fun Obj.model(base:File, name:String):RigIR {
    val nodes=objs("nodes")
    val w=f("width")
    val h=f("height")
    val p=objs("params")
    val groups=objs("parts")
    val params=p.map{ Parameter(it.getS("id"),it.getS("name"),it.f("min"),it.f("max"),it.f("def")) }
    val meshes=nodes.map{ m ->
        val geom=MeshGeometry(m.floats("positions"),m.floats("uv"),m.ints("triangles"))
        val channels:Channels= if(m.bool("fade")) mapOf(Channel.OPACITY to m.grid<ChannelValue>{ChannelValue.Scalar(it.f("opacity"))}) else emptyMap()
        val offsets=m.grid{ MeshOffsets(it.floats("d")) }
        for(c in offsets.cells) check(c.form.deltas.size==geom.positions.size) { m.getS("id") }
        Mesh(m.getS("id"),m.getS("name"),m.p(),maskedBy=m.strings("masks"),invertMask=m.bool("invert"),
            geometry=geom,offsets=offsets,channels=channels,drawOrder=m.f("order"),opacity=m.f("alpha"),
            page=m.i("page"),tile=m.getS("id"),culling=false)
    }
    val warps=objs("warps").map{ d -> Deformer.Warp(d.getS("id"),d.getS("name"),d.p(),d.getS("part"),
        d.i("rows"),d.i("cols"),true,d.grid{ LatticePoints(it.floats("p")) }) }
    val pages=objs("pages").map{TexturePage(it.i("w"),it.i("h"),Bytes.wrap(base.resolve(it.getS("file")).readBytes()))}
    val tiles=nodes.map{m -> TextureTile(m.getS("id"),m.getS("name"),m.i("w"),m.i("h"),
        TilePlacement(m.i("page"),m.f("ax"),m.f("ay"),1f,1f,0f),SourceRef("SourcePSD",m.getS("id"),true)) }
    val art=nodes.map{m ->
        val b=base.resolve("tiles/"+m.getS("id")+".rgba").readBytes()
        check(b.size.toLong()==m.i("w").toLong()*m.i("h")*4) { "Incorrect RGBA tile size for "+m.getS("id") }
        TileArt(m.getS("id"),m.i("w"),m.i("h"),Bytes.wrap(b))
    }
    val parts=groups.map { g ->
        Part(g.getS("id"),g.getS("name"), nodes.asReversed().filter{it.getS("part")==g.getS("id")}.map{ChildRef.MeshRef(it.getS("id"))})
    }
    val layers=nodes.map{m -> SourceLayer(m.getS("id"),m.getS("name"),parts.first{it.id==m.getS("part")}.name,
        m.i("x"),m.i("y"),m.i("w"),m.i("h"),true) }
    return RigIR(
        canvas=Canvas(w,h,w/2,-h/2,w),
        parameters=params,parameterLinks=items("links").map{ ParameterLink(it.jsonArray[0].jsonPrimitive.content,it.jsonArray[1].jsonPrimitive.content) },
        parameterTree=p.groupBy{it.getS("group")}.entries.mapIndexed{idx,g ->
            ParameterNode.Group("ParamGroup"+idx,g.key,idx<3,g.value.map{ParameterNode.Param(it.getS("id"))}) },
        parameterRoles=objs("roles").map{ParameterRole(it.getS("id"),it.strings("ids"))},
        parts=parts,rootChildren=parts.asReversed().map{ChildRef.PartRef(it.id)},deformers=warps,meshes=meshes,
        textures=Textures(pages,meshes.associate{it.id to it.page},pages.map{PageSize(it.width,it.height)},tiles,tileArt=art),
        authoring=Authoring(runtime="Cubism53",sources=listOf(SourceFile("SourcePSD","$name.psd",null,"PSD",layers))),
        physics=Physics(objs("physics").map{it.sim()},30f),clips=objs("motions").map{it.anim()},
        advanced=AdvancedIR(expressions=objs("expressions").map{it.expression()}),
        hitAreas=objs("hits").map{ HitAreaIR(it.getS("id"),it.getS("id"),it.strings("ids")) }
    )
}

fun main(args:Array<String>) {
    require(args.size == 2) { "Pass the build and staging directories via export.py" }
    val base=File(args[0]).canonicalFile
    val out=File(args[1]).canonicalFile
    val input=Json.parseToJsonElement(base.resolve("rig.json").readText()).jsonObject
    val name=input.getS("name")
    val ir=input.model(base,name)
    val opts=ExportOptions(baseName=name,settings=mapOf("timestamp" to System.currentTimeMillis().toString()))
    val run=out.resolve("Runtime")
    val edit=out.resolve("Source")
    val bundle=Moc3Target.bundle(ir.copy(authoring=ir.authoring.copy(runtime="Cubism50")),opts)
    println("Rig: "+ir.meshes.size+" meshes / "+ir.deformers.size+" warps / "+ir.parameters.size+" params")
    println("Runtime notices: "+bundle.report.notices.size+" "+bundle.report.notices.take(3))
    for(file in bundle.files) {
        val path=run.resolve(file.name).canonicalFile
        check(path.toPath().startsWith(run.toPath()) && !path.exists()) { "Invalid or duplicate bundle path: "+file.name }
        path.parentFile.mkdirs()
        path.writeBytes(file.bytes)
    }
    edit.mkdirs()
    val target=Cmo3Target()
    val converted=target.convert(ir,opts)
    println("Editor notices: "+converted.report.notices.size+" "+converted.report.notices.take(3))
    val losses=target.can3Losses(ir,opts)
    if (losses.isNotEmpty()) println("Animation notices: "+losses.size+" "+losses.take(3))
    val notices=buildJsonObject {
        put("runtime", JsonArray(bundle.report.notices.map { JsonPrimitive(it.toString()) }))
        put("editor", JsonArray(converted.report.notices.map { JsonPrimitive(it.toString()) }))
        put("animation", JsonArray(losses.map { JsonPrimitive(it.toString()) }))
    }
    out.resolve("export-notices.json").writeText(notices.toString())
    val output=edit.resolve("$name.cmo3")
    Cmo3.write(converted.model,output)
    target.can3(ir,opts,converted)?.let { edit.resolve("$name.can3").writeBytes(it) }
    val saved=Cmo3.read(output).root as CModelSource
    val round=Cmo3Import.fromModelSource(saved)
    val sim=saved.physicsSettingsSourceSet as CPhysicsSettingsSourceSet
    val groups=Cmo3Import.elementsOf(sim._sourceCubismPhysics).filterIsInstance<CPhysicsSettingsSource>()
    check(groups.size==ir.physics.groups.size)
    for((g,p) in groups.zip(ir.physics.groups)){
        check(Cmo3Import.elementsOf(g.inputs).size==p.inputs.size)
        check(Cmo3Import.elementsOf(g.outputs).size==p.outputs.size)
        check(Cmo3Import.elementsOf(g.vertices).size==p.segments.size+1)
    }
    println("Readback: "+round.meshes.size+" meshes, "+round.deformers.size+" warps, "+round.parameters.size+" parameters, "+round.textures.tiles.size+" tiles, "+groups.size+" physics")
    for ((actual, expected) in listOf(
        round.meshes.map{it.id} to ir.meshes.map{it.id},
        round.parameters.map{it.id} to ir.parameters.map{it.id},
        round.deformers.map{it.id} to ir.deformers.map{it.id}
    )) {
        check(actual.sorted() == expected.sorted()) { "CMO3 readback ID mismatch" }
    }
    check(round.textures.tiles.size == ir.textures.tiles.size) { "CMO3 readback texture tile count mismatch" }
}
