# Read one bounded release document; print nothing unless its structure is valid.
# Modes: official (version feed), github (release array), digest (one exact tag).
# Use LC_ALL=C. Decode ASCII JSON escapes before matching keys and path components.
function fail() { exit 2 }
function space(    c) {
    while (pos <= doclen && chars[pos] ~ /[ \t\r\n]/) pos++
}
function string_token(    c,e,i,n,d,h,out,large) {
    pos++
    while (pos <= doclen) {
        c=chars[pos++]
        if (c=="\"") return large ? "\001" : out
        if (c=="\\") {
            e=chars[pos++]
            if (e=="\"" || e=="\\" || e=="/") c=e
            else if (e=="u") {
                n=0
                for (i=0;i<4;i++) {
                    h=tolower(chars[pos++]); d=index("0123456789abcdef",h)
                    if (h=="" || d==0) fail()
                    n=n*16+d-1
                }
                c=(n>=32 && n<=126) ? sprintf("%c",n) : "\001"
            } else if (e ~ /^[bfnrt]$/) c="\001"
            else fail()
        } else if (c ~ /[[:cntrl:]]/) fail()
        if (!large) {
            if (length(out)>=1024) large=1
            else out=out c
        }
    }
    fail()
}
function value(depth,    id,c,key,first,start,raw,j,k) {
    if (depth>32 || ++nodes>50000) fail()
    id=nodes; space(); c=chars[pos]
    if (c=="{") {
        type[id]="object"; pos++; space()
        if (chars[pos]=="}") { pos++; return id }
        while (1) {
            if (chars[pos]!="\"") fail()
            key=string_token(); space()
            if (chars[pos++]!=":" || (id SUBSEP key) in child) fail()
            child[id,key]=value(depth+1); space(); c=chars[pos++]
            if (c=="}") return id
            if (c!=",") fail()
            space()
        }
    } else if (c=="[") {
        type[id]="array"; pos++; space()
        if (chars[pos]=="]") { pos++; return id }
        while (1) {
            j=value(depth+1); child[id,++count[id]]=j; space(); c=chars[pos++]
            if (c=="]") return id
            if (c!=",") fail()
        }
    } else if (c=="\"") {
        type[id]="string"; val[id]=string_token()
    } else {
        start=pos
        while (pos <= doclen && chars[pos] ~ /[a-zA-Z0-9.+-]/) pos++
        if (pos-start>64) fail()
        raw=""
        for (k=start;k<pos;k++) raw=raw chars[k]
        if (raw!="true" && raw!="false" && raw!="null" && raw !~ /^-?(0|[1-9][0-9]*)([.][0-9]+)?([eE][+-]?[0-9]+)?$/) fail()
        type[id]="literal"; val[id]=raw
    }
    return id
}
function field(o,k,t,    i) {
    i=child[o,k]
    return type[i]==t ? val[i] : ""
}
function tag_ok(t) {
    return t ~ /^v(0|[1-7])\.(0|[1-9][0-9]?)\.(0|[1-9][0-9]?)(-beta\.[1-9][0-9]?(\.[1-7])?)?$/
}
function release(o,    tag,pre,a,i,entry,n,sz,url,h,base,selected) {
    if (type[o]!="object") fail()
    tag=field(o,"tag_name","string")
    if (!tag_ok(tag) || field(o,"draft","literal")!="false") return
    if (++seen[tag]>1) fail()
    pre=(tag ~ /-beta\./) ? "true" : "false"
    if (field(o,"prerelease","literal")!=pre || (mode=="digest" && tag!=wanted_tag)) return
    a=child[o,"assets"]
    if (type[a]!="array") return
    for (i=1;i<=count[a];i++) {
        entry=child[a,i]
        if (type[entry]!="object") fail()
        if (field(entry,"name","string")==asset) { selected=entry; n++ }
    }
    if (n!=1) return
    sz=field(selected,"size","literal")
    if (sz !~ /^[1-9][0-9]*$/ || sz+0>268435456) return
    url=field(selected,"browser_download_url","string")
    h=tolower(field(selected,"digest","string"))
    if (length(h)!=71 || substr(h,1,7)!="sha256:" || substr(h,8) ~ /[^0-9a-f]/) h=""
    else h=substr(h,8)
    if (mode=="official") {
        base="Agent2Builder/agent2api-releases/" tag "/"
        if (h=="" || (url!="https://cdn.agent2api.dev/agent2api/installers/" base h "/" asset && url!="https://agent2api.dev/downloads/" base asset)) return
    } else {
        if (url!="https://github.com/" upstream "/releases/download/" tag "/" asset) return
    }
    if (mode=="digest") { if (h!="") rows[++nrows]=h }
    else rows[++nrows]=tag " " (pre=="true" ? 1 : 0)
}
BEGIN {
    RS=sprintf("%c",0)
    s=getline doc
    if (s!=1 || (s=getline extra)!=0 || length(doc)>2097152) fail()
    doclen=length(doc); split(doc,chars,"")
    pos=1; root=value(0); space()
    if (pos<=doclen) fail()
    if (mode=="digest") release(root)
    else {
        if (mode=="official") {
            if (type[root]!="object" || field(root,"schemaVersion","literal")!="1" || field(root,"repository","string")!="Agent2Builder/agent2api-releases") fail()
            root=child[root,"releases"]
        } else if (mode!="github") fail()
        if (type[root]!="array") fail()
        for (r=1;r<=count[root];r++) release(child[root,r])
    }
    for (r=1;r<=nrows;r++) print rows[r]
}
