import React from "react";
import {AbsoluteFill, Composition, registerRoot, useCurrentFrame, interpolate} from 'remotion';
import {DigitRoll} from './DigitRoll';

const Card = ({title, value}) => {
 const f=useCurrentFrame();
 const t=interpolate(f,[0,16],[0,1],{extrapolateRight:'clamp'});
 const ready=1-(1-t)**3;
 return <AbsoluteFill style={{background:'radial-gradient(ellipse at 25% 0%, #203947,#08141e 68%)', color:'#f9f6ec', alignItems:'center', justifyContent:'center', fontFamily:'Noto Sans Gujarati, Noto Sans Devanagari, sans-serif', fontWeight:700}}>
 <div style={{display:'flex',alignItems:'center',fontVariantNumeric:'tabular-nums',fontFamily:'monospace'}}>
 <DigitRoll value={value} delay={3} fontSize={value.length>5?115:160} color="#ffc446"/></div>
 <div style={{height:5,width:200*ready, background:'#68dfd9', margin:'20px 0 42px'}} />
 <div style={{fontSize:title.length>24?39:56,textAlign:'center',width:'90%',opacity:ready,transform:'translateY('+((1-ready)*50)+'px)'}}>{title}</div>
 </AbsoluteFill>
};
const Studio=()=> <Composition id="StudioCard" component={Card} durationInFrames={90} fps={30} width={1280} height={720} defaultProps={{title:'Studio',value:'01'}}/>;
registerRoot(Studio);
