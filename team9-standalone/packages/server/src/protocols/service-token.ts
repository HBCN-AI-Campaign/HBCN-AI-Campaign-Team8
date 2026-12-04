import { randomUUID } from 'node:crypto';
import { importPKCS8, importSPKI, jwtVerify, SignJWT, type JWTPayload } from 'jose';
import { AppError } from '../shared/errors.js';

interface TokenBinding {issuer:string;audience:string;subject:string}

/** Short-lived ES256 service credentials between internal processes. Keys come from server secrets only. */
export async function serviceTokenSigner(privateKey:string,binding:TokenBinding){
  const key=await importPKCS8(privateKey,'ES256');
  return (claims:Record<string,string>)=>new SignJWT(claims).setProtectedHeader({alg:'ES256'})
    .setIssuer(binding.issuer).setAudience(binding.audience).setSubject(binding.subject)
    .setJti(randomUUID()).setIssuedAt().setExpirationTime('2m').sign(key);
}

export async function serviceTokenVerifier(publicKey:string,binding:TokenBinding){
  const key=await importSPKI(publicKey,'ES256');
  return async(header:string|undefined):Promise<JWTPayload>=>{
    if(!header?.startsWith('Bearer '))throw new AppError(401,'service_authentication_required');
    try{
      const {payload}=await jwtVerify(header.slice(7),key,{issuer:binding.issuer,audience:binding.audience,subject:binding.subject,
        algorithms:['ES256'],requiredClaims:['sub','iat','exp','jti'],maxTokenAge:'5m'});
      if(payload.exp!-payload.iat!>300)throw new Error();
      return payload;
    }catch{throw new AppError(401,'invalid_service_credential');}
  };
}
