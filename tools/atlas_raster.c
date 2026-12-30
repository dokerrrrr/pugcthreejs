/* Offline catalogue baker. Native triangle order, repeating base colour and
 * perspective-correct UVs. This is a two-sided observation, not collision. */
#include <math.h>
#include <stdint.h>
#include <stddef.h>

static int mod(int n, int d) { return ((n % d) + d) % d; }

static void sample(const uint8_t *tex, int w, int h, float u, float v, float rgba[4]) {
    float x = (u - floorf(u))*w - .5f, y = (v - floorf(v))*h - .5f;
    int i = (int)floorf(x), j = (int)floorf(y);
    float dx = x-i, dy = y-j;
    for (int channel=0; channel<4; ++channel) {
        const uint8_t *p = tex + channel;
        float a = p[(mod(j,h)*w+mod(i,w))*4], b = p[(mod(j,h)*w+mod(i+1,w))*4];
        float c = p[(mod(j+1,h)*w+mod(i,w))*4], d = p[(mod(j+1,h)*w+mod(i+1,w))*4];
        rgba[channel] = ((1-dx)*a+dx*b)*(1-dy)+((1-dx)*c+dx*d)*dy;
    }
}

/* Transform expressed as 3 affine rows into centred, normalized camera space.
 * In perspective mode a unit sphere fits inside the frustum. */
void draw(int n, int size, const float *vertices, const int32_t *idx, const float *uv,
          const uint8_t *uv_ok, const int32_t *slots, const uint8_t *const *images, const int32_t *wh,
          const float *cutoff, const float *mat, float distance,
          float *depth, int32_t *owner, uint8_t *observed, uint8_t *rgba) {
    for (int t=0; t<n; ++t) {
        float x[3],y[3],z[3],r[3];
        for (int k=0; k<3; ++k) {
            const float *p = vertices + 3*idx[3*t+k];
            float q[3];
            for (int a=0; a<3; ++a) {
                const float *m=mat+a*4;
                q[a]=m[0]*p[0]+m[1]*p[1]+m[2]*p[2]+m[3];
            }
            z[k]=q[2];
            r[k]=distance > 0 ? distance/(distance-z[k]) : 1.f;
            x[k]=(.5f+.5f*q[0]*r[k])*size-.5f;
            y[k]=(.5f-.5f*q[1]*r[k])*size-.5f;
        }
        float x1=x[1]-x[0], x2=x[2]-x[0], y1=y[1]-y[0], y2=y[2]-y[0];
        float det=x1*y2-x2*y1;
        if (fabsf(det)<1e-10f) continue;
        int left=(int)ceilf(fminf(x[0],fminf(x[1],x[2]))-.0001f);
        int right=(int)floorf(fmaxf(x[0],fmaxf(x[1],x[2]))+.0001f);
        int top=(int)ceilf(fminf(y[0],fminf(y[1],y[2]))-.0001f);
        int bottom=(int)floorf(fmaxf(y[0],fmaxf(y[1],y[2]))+.0001f);
        if (left<0) left=0;
        if (top<0) top=0;
        int s=slots[t];
        for (int j=top;j<=bottom && j<size;++j) for (int i=left;i<=right && i<size;++i) {
            float b=((i-x[0])*y2-(j-y[0])*x2)/det;
            float c=((j-y[0])*x1-(i-x[0])*y1)/det;
            float a=1-b-c;
            if (a<-.00001f || b<-.00001f || c<-.00001f) continue;
            if (distance>0) {
                float inv=1/(a*r[0]+b*r[1]+c*r[2]);
                a*=r[0]*inv; b*=r[1]*inv; c*=r[2]*inv;
            }
            float zz=a*z[0]+b*z[1]+c*z[2];
            int at=j*size+i;
            if (depth[at]>=zz) continue;
            int known=images[s] && uv_ok[t];
            /* Hatch is preview-only, never a colour sample. Keep unknown
             * surfaces in the depth buffer instead of exposing what lies behind. */
            int stripe=((i+j)/4)%2;
            float color[4]={stripe?224:65,stripe?60:20,stripe?173:54,255};
            if (known) {
                const float *st=uv+t*6;
                float u=a*st[0]+b*st[2]+c*st[4], v=a*st[1]+b*st[3]+c*st[5];
                sample(images[s],wh[2*s],wh[2*s+1],u,1-v,color);
                if (color[3]<cutoff[s]) continue;
            }
            depth[at]=zz;
            owner[at]=s;
            observed[at]=known;
            for (int l=0;l<3;++l) rgba[at*4+l]=(uint8_t)(color[l]+.5f);
            rgba[at*4+3]=255;
        }
    }
}
